"""Local email/password authentication provider."""

import logging
from collections.abc import Awaitable, Callable, Collection
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway.auth.account_acts import Actor
from app.gateway.auth.models import User
from app.gateway.auth.password import equalize_password_timing, hash_password_async, needs_rehash, verify_password_async
from app.gateway.auth.providers import AuthProvider
from app.gateway.auth.repositories.base import UserRepository

logger = logging.getLogger(__name__)


class LocalAuthProvider(AuthProvider):
    """Email/password authentication provider using local database."""

    def __init__(self, repository: UserRepository):
        """Initialize with a UserRepository.

        Args:
            repository: UserRepository implementation (SQLite)
        """
        self._repo = repository

    async def authenticate(self, credentials: dict) -> User | None:
        """Authenticate with email and password.

        Args:
            credentials: dict with 'email' and 'password' keys

        Returns:
            User if authentication succeeds, None otherwise
        """
        email = credentials.get("email")
        password = credentials.get("password")

        if not email or not password:
            return None

        user = await self._repo.get_user_by_email(email)
        if user is None:
            # Spend the verification this lookup skipped: an unknown address
            # must not answer faster than a wrong password, or response time
            # enumerates which addresses have accounts.
            await equalize_password_timing()
            return None

        if user.password_hash is None:
            # OAuth user without local password — same reasoning.
            await equalize_password_timing()
            return None

        if not await verify_password_async(password, user.password_hash):
            return None

        if needs_rehash(user.password_hash):
            try:
                return await self._repo.rehash_password(
                    str(user.id),
                    expected_password_hash=user.password_hash,
                    expected_token_version=user.token_version,
                    password_hash=await hash_password_async(password),
                )
            except Exception:
                # Rehash is an opportunistic upgrade; a transient DB error must not
                # prevent an otherwise-valid login from succeeding.
                logger.warning("Failed to rehash password for user %s; login will still succeed", user.email, exc_info=True)

        return user

    async def get_user(self, user_id: str, *, session: AsyncSession | None = None) -> User | None:
        """Get user by ID, in the caller's transaction if it lends one."""
        return await (self._repo.get_user_by_id(user_id) if session is None else self._repo.get_user_by_id(user_id, session=session))

    async def create_user(
        self,
        email: str,
        password: str | None = None,
        system_role: str = "user",
        needs_setup: bool = False,
        *,
        signing_in: bool = False,
        added_by: Actor | None = None,
        admit: Callable[[Any], Awaitable[object]] | None = None,
    ) -> User:
        """Create a new local user.

        Args:
            email: User email address
            password: Plain text password (will be hashed)
            system_role: Role to assign ("admin" or "user")
            needs_setup: If True, user must complete setup on first login
            signing_in: The person gets a session with the account: recorded as their first sign-in
            added_by: Who added the person; None when they came by themselves
            admit: Asks in the creating transaction whether they still may

        Returns:
            Created User instance
        """
        password_hash = await hash_password_async(password) if password else None
        user = User(
            email=email,
            password_hash=password_hash,
            system_role=system_role,
            needs_setup=needs_setup,
            last_sign_in_at=datetime.now(UTC) if signing_in else None,
        )
        return await self._repo.create_user(user, added_by=added_by, admit=admit)

    async def create_first_admin(self, email: str, password: str) -> User | None:
        """Create the first admin account and record its sign-in, or return None if an admin has ever existed.

        The check and the insert are one atomic claim in the repository, so
        concurrent first-boot requests cannot both succeed.

        Args:
            email: Admin email address
            password: Plain text password (will be hashed)

        Returns:
            Created admin User, or None if the system already has an admin
        """
        password_hash = await hash_password_async(password)
        user = User(email=email, password_hash=password_hash, system_role="admin", needs_setup=False, last_sign_in_at=datetime.now(UTC))
        return await self._repo.create_first_admin(user)

    async def record_local_sign_in(self, user: User) -> bool:
        """Record a password sign-in before its session is given; False when the account changed since *user* was read."""
        return await self._repo.record_local_sign_in(str(user.id), token_version=user.token_version)

    async def is_last_administrator(self, user: User) -> bool:
        """Whether nobody else could administer without this account."""
        return await self._repo.is_last_administrator(str(user.id))

    async def list_ends_role(self, user: User, *, listed: Collection[str], email: str) -> bool:
        """Whether the administrators' list, read for this address, would end the role of this administrator."""
        return await self._repo.list_ends_role(str(user.id), listed=listed, email=email)

    async def let_in_unrecorded(self, user: User, cause: Exception) -> User | None:
        """The account as it is stored, when its sign-in could not be written and it may be let in all the same.

        None for an account that says it never signed in: that must stay true,
        so without the record there is no session. The caller still checks that
        the account is on.
        """
        stored = await self.get_user(str(user.id))
        if stored is None or (stored.sign_ins_recorded and stored.last_sign_in_at is None):
            logger.error("The first sign-in to account %s was refused: it could not be recorded (%s)", user.id, type(cause).__name__)
            return None
        logger.warning("The time of a sign-in to account %s was not noted (%s)", user.id, type(cause).__name__)
        return stored

    async def administrator_has_existed(self) -> bool:
        """Whether the first set-up is closed for good."""
        return await self._repo.administrator_has_existed()

    async def first_administrator(self) -> User | None:
        """The oldest administrator who is not deleted, rather one who is on."""
        return await self._repo.first_administrator()

    async def get_user_by_oauth(self, provider: str, oauth_id: str) -> User | None:
        """Get user by OAuth provider and ID."""
        return await self._repo.get_user_by_oauth(provider, oauth_id)

    async def count_users(self) -> int:
        """Return total number of registered users."""
        return await self._repo.count_users()

    async def count_admin_users(self) -> int:
        """Return number of admin users."""
        return await self._repo.count_admin_users()

    async def update_user(self, user: User) -> User:
        """Update an existing user."""
        return await self._repo.update_user(user)

    async def replace_password(self, user: User, password_hash: str, *, new_email: str | None = None) -> User | None:
        """Change the credentials verified by this interactive request."""
        return await self._repo.replace_password(
            str(user.id),
            password_hash,
            expected_password_hash=user.password_hash,
            expected_token_version=user.token_version,
            new_email=new_email,
            needs_setup=False if new_email is not None else None,
        )

    async def get_user_by_email(self, email: str) -> User | None:
        """Get user by email."""
        return await self._repo.get_user_by_email(email)

    async def record_sign_in(
        self,
        user: User,
        *,
        says: str | None = None,
        email: str | None = None,
        role_of_email: bool = False,
        listed: Collection[str] | None = None,
        only_with_email: bool = False,
    ) -> bool:
        """Write what a provider sign-in changed on an existing account (role, issuer, the stamp, and the address when it follows).

        Returns whether the address followed; ``False`` also when another
        account took it between the caller's check and this write. A
        ``role_of_email`` is then not stored either. With ``listed`` the role
        is read from that list, for the address the account has in the end.
        """
        return await self._repo.record_sign_in(
            str(user.id),
            system_role=says,
            oauth_issuer=user.oauth_issuer,
            last_sign_in_at=user.last_sign_in_at,
            email=email,
            display_name=user.display_name,
            role_of_email=role_of_email,
            listed=listed,
            only_with_email=only_with_email,
        )

    async def release_email(self, user_id: str, *, replacement: str) -> str | None:
        """Give up an account's address, recording what it held; ``None`` when there was nothing to release."""
        return await self._repo.release_email(user_id, replacement=replacement)

    async def is_identity_disabled(self, issuer: str, subject: str) -> bool:
        """Whether the deployer turned this provider identity off (account or not)."""
        return await self._repo.is_identity_disabled(issuer, subject)

    async def create_oauth_user(
        self,
        email: str,
        oauth_provider: str,
        oauth_id: str,
        system_role: str = "user",
        oauth_issuer: str | None = None,
        last_sign_in_at: datetime | None = None,
        display_name: str | None = None,
    ) -> User:
        """Create a new user from an OAuth/OIDC login.

        Args:
            email: Verified email from the OIDC provider
            oauth_provider: Provider ID (e.g. 'keycloak', 'google')
            oauth_id: User's subject claim from the ID token
            system_role: Role to assign ("admin" or "user")
            oauth_issuer: The issuer whose assertion this is; the account is pinned to it

        Returns:
            Created User instance
        """
        user = User(
            email=email,
            display_name=display_name,
            password_hash=None,
            system_role=system_role,
            needs_setup=False,
            oauth_provider=oauth_provider,
            oauth_id=oauth_id,
            oauth_issuer=oauth_issuer,
            last_sign_in_at=last_sign_in_at,
        )
        return await self._repo.create_user(user)
