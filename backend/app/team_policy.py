"""Inspect installation-wide team permissions or interactively approve the installed proposal."""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import signal
import sys
from dataclasses import asdict
from pathlib import Path


def _settings():
    """Resolve just these two sections. Do not start plugins or load other pack areas."""
    import yaml

    from deerflow.config.app_config import AppConfig
    from deerflow.config.database_config import DatabaseConfig
    from deerflow.config.product_pack import ProductPackConfig

    path = AppConfig.resolve_config_path().absolute()
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    AppConfig._apply_database_defaults(data)
    db = DatabaseConfig.model_validate(AppConfig.resolve_env_variables(data["database"]))
    if db.backend == "memory":
        raise ValueError
    section = data.get("product_pack")
    pack = ProductPackConfig.model_validate(AppConfig.resolve_env_variables(section) if section is not None else {})
    root = Path(pack.path).absolute() if pack.path else None
    return path, db.model_copy(update={"echo_sql": False}), root


def _fingerprint(path):
    return hashlib.sha256(os.fsencode(path)).hexdigest()


def _coordinate(name):
    return name if re.fullmatch(r"[a-zA-Z0-9_.:-]+", name) else "sha256 " + _fingerprint(name)


async def _postgres_endpoint(connection):
    # SQLAlchemy's URL can omit both host and port. asyncpg keeps the actual
    # endpoint it chose (including query, environment and failover choices)
    # for cancelling queries. Fail closed if its representation changes.
    raw = await connection.get_raw_connection()
    address = getattr(raw.driver_connection, "_addr", None)
    if isinstance(address, str):
        host, filename = os.path.split(address)
        match = re.fullmatch(r"\.s\.PGSQL\.([1-9][0-9]{0,4})", filename)
        if not match or not os.path.isabs(host):
            raise ValueError
        port = int(match[1])
    elif isinstance(address, tuple) and len(address) == 2:
        host, port = address
    else:
        raise ValueError
    if not isinstance(host, str) or not host or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError
    return _fingerprint(host), port


async def _target(connection, settings):
    path, db, root = settings
    target = {"config_path_sha256": _fingerprint(path), "pack_path_sha256": _fingerprint(root) if root else None, "backend": db.backend}
    async with connection.begin():
        if db.backend == "sqlite":
            actual = Path((await connection.exec_driver_sql("PRAGMA database_list")).one().file)
            if actual != Path(db.sqlite_path).resolve(strict=True):
                raise ValueError
            info = actual.stat()
            return dict(target, file_path_sha256=_fingerprint(actual), device=info.st_dev, inode=info.st_ino)

        # The first schema on search_path need not contain the table.
        row = (
            await connection.exec_driver_sql("""
            SELECT current_database() AS db, host(inet_server_addr()) AS address, inet_server_port() AS port,
                   n.nspname AS schema_name, c.oid AS relation
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE c.oid = pg_catalog.to_regclass('team_policy')
        """)
        ).one()
    if db.postgres_schema and row.schema_name != db.postgres_schema:
        raise ValueError
    await connection.execution_options(schema_translate_map={None: row.schema_name})
    host_digest, port = await _postgres_endpoint(connection)
    return dict(
        target,
        host_sha256=host_digest,
        configured_port=port,
        server=row.address,
        port=row.port,
        database=_coordinate(row.db),
        schema=_coordinate(row.schema_name),
        relation=row.relation,
    )


def _show(text):
    if sys.stdout.write(text) != len(text):
        raise OSError
    sys.stdout.flush()


def _terminal():
    reader, writer = sys.stdin.fileno(), sys.stdout.fileno()
    return os.isatty(reader) and os.isatty(writer) and os.path.samestat(os.fstat(reader), os.fstat(writer))


def _confirm(display):
    code = hashlib.sha256(secrets.token_bytes(16) + display.encode()).hexdigest()[:12]
    _show(f"Type {code} to apply these rules here, or press Enter to cancel.\n")
    # Interrupt a blocking terminal read immediately, even under asyncio.run.
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        return _terminal() and sys.stdin.readline(128) == code + "\n"
    finally:
        signal.signal(signal.SIGINT, previous)


def _rules(policy):
    return dict(json.loads(policy.text), sha256=policy.digest)


def _report(target, revision, active, proposal, review):
    result = {
        "target": target,
        "scope": "Check this target against the intended installation. A running Gateway may use earlier settings.",
        "active": dict(_rules(active), revision=revision) if active else None,
        "pack": proposal.report(),
        "proposed": _rules(proposal.policy) if proposal.policy else None,
        "differs": active != proposal.policy if review else None,
    }
    if review:
        result.update(
            guide="Gains and losses list action then role. Move pairs list source then destination. Readmission pairs list removal then admission.",
            limits="Use the current role alone. A parent role grants no authority below it. Moves cannot create cycles. Changes affect future actions only.",
            gained=review.gained,
            lost=review.lost,
            before=asdict(review.before),
            after=asdict(review.after),
            warnings=review.warnings,
        )
    return json.dumps(result, indent=2) + "\n"


def _refuse(reason):
    print(reason, file=sys.stderr, flush=True)
    return 1


async def _run(apply):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.gateway.teams import Deployment
    from deerflow.access.team_pack import read_proposal
    from deerflow.access.team_policy import PolicyError, preview
    from deerflow.persistence.engine import close_engine, get_engine, init_engine_from_config

    failure = "Cannot read configuration or open the existing database. Check the deployment settings and schema."
    try:
        if apply and not _terminal():
            return _refuse("Use one private terminal for input and output.")
        settings = _settings()
        _, database, root = settings
        await init_engine_from_config(database, existing_only=True, read_only=not apply)
        failure = "Cannot verify the active policy. Check the database and restore trusted data before trying again."
        # Keep one physical connection and bind the ORM to the actual schema.
        # Each read ends its transaction before prompting.
        async with get_engine().connect() as connection:
            target = await _target(connection, settings)
            deployment = Deployment(async_sessionmaker(connection, expire_on_commit=False))
            proposal = read_proposal(root)
            try:
                revision, active = await deployment.current()
            except PolicyError:
                _show(_report(target, None, None, proposal, None))
                return _refuse(failure)
            review = preview(active, revision, proposal.policy) if proposal.policy else None
            failure = "Review interrupted or display failed. No change made."
            display = _report(target, revision, active, proposal, review)
            _show(display)
            if not review:
                if apply or proposal.fault:
                    return _refuse("No usable proposal. Check the installed pack and review again.")
                return 0
            if not apply:
                return 0
            if active == review.candidate:
                _show("The reviewed rules are already active. No change made.\n")
                return 0
            if not _confirm(display):
                return _refuse("Cancelled. No change made.")
            failure = "Cannot verify the same installation and proposal. Review again."
            if _settings() != settings or await _target(connection, settings) != target:
                return _refuse(failure)
            installed = read_proposal(root)
            if installed.policy != review.candidate:
                return _refuse(installed.report() + ". Proposal unavailable or changed. Review again.")
            failure = "Outcome uncertain. Run without --apply to inspect the database before making another change."
            try:
                committed = await deployment.apply(review, installed.policy.text)
            except PolicyError:
                return _refuse("Active policy unavailable or changed. Check the database and review again.")
            latest = read_proposal(root)
            comparison = "comparison unavailable"
            if latest.policy:
                comparison = "same" if latest.policy == review.candidate else "different"
            _show(f"Committed revision {committed}, sha256 {review.candidate.digest}\nPack when rechecked ({comparison}) {latest.report()}\n")
            return 0
    except (Exception, KeyboardInterrupt):
        return _refuse(failure)
    finally:
        await close_engine()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--apply", action="store_true", help="review and confirm in a private terminal")
    args, extra = parser.parse_known_args(argv)
    if extra:
        parser.error("Only --apply is accepted")
    level = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        return asyncio.run(_run(args.apply))
    except (Exception, KeyboardInterrupt):
        return _refuse("Command interrupted. Run without --apply to inspect the active policy before deciding again.")
    finally:
        logging.disable(level)


if __name__ == "__main__":
    raise SystemExit(main())
