"""Local operator commands for service switches and client setup."""

import argparse
import json
import sys
from pathlib import Path

from app.connections.service import ConnectionRefusal, build_service
from deerflow.config.app_config import AppConfig
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.service_pack import pack_summary

_OPERATOR_DIRECTORY = Path("/srv/hartmesh/operator")
_COMMANDS = ("models", "review", "status", "services", "pack", "enable", "disable", "set-client", "clear-client")


class _CommandError(Exception):
    """Safe to print. Never constructed from raw CLI arguments or exception messages."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse errors may echo a secret an operator mistakenly passed as an argument.
        raise _CommandError("invalid arguments; " + self.format_usage().strip()) from None


def _parser():
    parser = _Parser(prog="cn", add_help=False, allow_abbrev=False)
    verbs = parser.add_subparsers(dest="command", required=True)
    for command in _COMMANDS:
        verb = verbs.add_parser(command, add_help=False, allow_abbrev=False)
        if command in ("enable", "disable"):
            verb.add_argument("service_id")
        if command in ("clear-client", "set-client"):
            verb.add_argument("client_key")
        if command == "review":
            verb.add_argument("service_id")
            verb.add_argument("scope", choices=["personal", "company"])
        if command == "models":
            verb.add_argument("--check", type=Path)
            verb.add_argument("action", nargs="?", choices=["reach", "check"])
            verb.add_argument("setting", nargs="?")
        if command == "pack":
            verb.add_argument("--candidate", type=Path)
        if command == "set-client":
            verb.add_argument("--client-id", required=True)
    return parser


def _load_service():
    try:
        config = AppConfig.from_file()
    except Exception as exc:
        # Configuration, SQL and validation exceptions may include secrets in their messages.
        raise _CommandError(f"the configuration /srv/hartmesh/home/config.yaml cannot be loaded: {type(exc).__name__}") from None
    return build_service(config, existing_only=True)


def _read_client_secret(client_id):
    # The longest valid input is 1000 characters followed by CRLF.
    value = sys.stdin.read(1003)
    if value.endswith("\r\n"):
        value = value[:-2]
    elif value.endswith(("\n", "\r")):
        value = value[:-1]
    if not (1 <= len(client_id) <= 255 and client_id.isprintable() and len(value) <= 1000 and (not value or value.isprintable())):
        raise _CommandError("the client ID and the client secret must each be one line of printable characters")
    return value or None


def _execute(service, options, secret):
    command = options.command
    if command == "status":
        result = service.status()
        total = sum(result["connections"].values())
        count = result["by_state"]["needs_reconnect"]
        note = f"connections on: {total} connection{'s' if total != 1 else ''}, {count} {'needs' if count == 1 else 'need'} reconnecting; sign-in {result['sign_in']}"
    elif command == "services":
        result = service.services()
        count = len(result["services"])
        note = f"{count} service{'s' if count != 1 else ''}"
    elif command == "pack":
        catalogue = service.catalog
        if options.candidate:
            try:
                candidate = options.candidate.resolve()
            except (OSError, RuntimeError, ValueError) as exc:
                raise _CommandError("the candidate pack must resolve inside the operator directory") from exc
            if not candidate.is_relative_to(_OPERATOR_DIRECTORY.resolve()):
                raise _CommandError("the candidate pack must resolve inside the operator directory")
            catalogue = load_service_pack(candidate, verification=service.verification)
        result = {"pack": service.pack(catalogue)}
        if options.candidate:
            from app.connections.model_command import inspect_pack
            from deerflow.config import where_text_goes

            models, refused = inspect_pack(candidate)
            result["pack"].update(models)
            if refused and where_text_goes.WHERE_TEXT_GOES_READY:
                # The Gateway would not start with this list.
                result["pack"].update(models_refused=refused, verdict="attention")
        note = pack_summary(catalogue)
    else:
        if command in ("enable", "disable"):
            result = service.set_enabled(options.service_id, command == "enable", actor="host:operator", operator=True)
        elif command == "set-client":
            result = service.set_client(options.client_key, options.client_id, secret, actor="host:operator", operator=True)
        else:
            result = service.clear_client(options.client_key, operator=True)
        note = result["verdict"].replace("_", " ") + ("; new sign-ins now use the company's own app" if "in_use" in result else "")
    return {**result, "command": command, "returncode": 0, "note": note}


def _run(options):
    if options.command == "models":
        from app.connections.model_command import CommandFault, inspect_models

        try:
            report = inspect_models(options)
        except CommandFault as exc:
            raise _CommandError(str(exc)) from None
        # The report is printed either way; anything under ``failing`` makes the exit status 1.
        return {**report, "command": "models", "returncode": 1 if report.get("failing") else 0}
    secret = _read_client_secret(options.client_id) if options.command == "set-client" else None
    service = _load_service()
    try:
        if options.command == "review":
            from app.connections.review_command import review

            try:
                return {"command": "review", "returncode": 0, **review(service, options.service_id, options.scope)}
            except (Exception, KeyboardInterrupt):
                raise _CommandError("review unavailable or changed. Check verification, session, connection and pack, then start again") from None
        return _execute(service, options, secret)
    finally:
        # A cleanup failure cannot undo a committed operator change.
        try:
            if close := getattr(service, "close", None):
                close()
        except Exception as exc:
            print(f"cn cleanup: {type(exc).__name__}", file=sys.stderr)


def main(argv=None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    command = arguments[0] if arguments and arguments[0] in _COMMANDS else None
    try:
        document = _run(_parser().parse_args(arguments))
    except (ConnectionRefusal, _CommandError) as exc:
        error = exc.operator_message if isinstance(exc, ConnectionRefusal) else str(exc)
        document = {"command": command, "returncode": 1, "note": "refused; nothing was changed", "error": error}
    except Exception as exc:
        document = {"command": command, "returncode": 1, "note": "refused; nothing was changed", "error": f"the command could not be completed: {type(exc).__name__}"}
    print(json.dumps(document, sort_keys=True))
    return document["returncode"]


if __name__ == "__main__":
    raise SystemExit(main())
