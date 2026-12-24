"""CLI tool to reset an admin password.

Usage:
    python -m app.gateway.auth.reset_admin
    python -m app.gateway.auth.reset_admin --email admin@example.com

Writes the new password to ``.deer-flow/admin_initial_credentials.txt``
(mode 0600) instead of printing it, so CI / log aggregators never see
the cleartext secret.
"""

from __future__ import annotations

import argparse
import asyncio
import secrets
import sys

from app.gateway.auth import account_rules
from app.gateway.auth.credential_file import write_initial_credentials
from app.gateway.auth.password import hash_password
from app.gateway.auth.repositories.base import UserNotFoundError
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.persistence.user.access import local_account


async def _run(email: str | None) -> int:
    from deerflow.config import get_app_config
    from deerflow.persistence.engine import (
        close_engine,
        get_session_factory,
        init_engine_from_config,
    )

    config = get_app_config()
    if not config.auth.local.enabled:
        # Sign-on only: there is no local password to reset, and putting one
        # on an account would not open anything -- a local password is no
        # way in here. Said before the database is touched.
        print(
            "Error: this deployment is sign-on only (auth.local.enabled: false). Local passwords are not a way in, so there is no admin password to reset; "
            "administrators come from admin_emails or from the company sign-in's claim, and without such a claim also from the page People or from accounts make-administrator.",
            file=sys.stderr,
        )
        return 1
    await init_engine_from_config(config.database)
    try:
        sf = get_session_factory()
        if sf is None:
            print("Error: persistence engine not available (check config.database).", file=sys.stderr)
            return 1

        repo = SQLiteUserRepository(sf)

        if email:
            user = await repo.get_user_by_email(email)
        else:
            # Never a deleted one, and rather one whose account is on and has a password.
            user = await repo.first_administrator(with_password_first=True)

        if user is None:
            if email:
                print(f"Error: user '{email}' not found.", file=sys.stderr)
            else:
                print("Error: no admin user found.", file=sys.stderr)
            return 1

        # A password on a company account is the way back in when the provider
        # is broken, so it is refused only while somebody has another way. One
        # left over from a provider that is no way in here is like any other.
        of_company = not local_account(user) and (await asyncio.to_thread(account_rules.sign_in_ways)).open_to(user)
        if email and of_company and (other := await repo.other_password_administrator(str(user.id))):
            print(
                f"Error: '{user.email}' signs in with the company account, so it gets no password here. Nothing was changed. The administrator '{other}' can sign in with a password; if that password is lost, use --email {other}.",
                file=sys.stderr,
            )
            return 1

        new_password = secrets.token_urlsafe(16)
        updated = await repo.replace_password(str(user.id), hash_password(new_password), needs_setup=True)
        if updated is None:
            raise UserNotFoundError(f"User {user.id} no longer exists")
        user = updated

        cred_path = write_initial_credentials(user.email, new_password, label="reset")
        print(f"Password reset for: {user.email}")
        print(f"Credentials written to: {cred_path} (mode 0600)")
        if of_company:
            print("This account now has a password of its own beside the company sign-in.")
        print("Next login will require setup (new email + password).")
        return 0
    finally:
        await close_engine()


def main() -> None:
    parser = argparse.ArgumentParser(description="Reset admin password")
    parser.add_argument("--email", help="Admin email (default: first admin found)")
    args = parser.parse_args()

    exit_code = asyncio.run(_run(args.email))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
