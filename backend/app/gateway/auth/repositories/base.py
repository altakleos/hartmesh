"""User repository interface for abstracting database operations."""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

from app.gateway.auth.account_acts import Actor
from app.gateway.auth.models import User


class LastAdminRemainsError(RuntimeError):
    """Raised when a role write would demote the last remaining active admin.

    Bootstrap lockout protection: raised inside the same serialized
    transaction that would perform the write, so the check-then-act window
    that two concurrent demotions could race through is closed.
    """


class LastActiveAdminError(RuntimeError):
    """Raised when an account write would disable the last active admin.

    "Active" = an enabled admin row: disabled admins cannot authenticate, so
    they cannot restore the deployment's management access. Raised inside the
    same serialized transaction that would perform the write (see
    ``LastAdminRemainsError`` for the race this closes).
    """


class UserNotFoundError(LookupError):
    """Raised when a user repository operation targets a non-existent row.

    Subclass of :class:`LookupError` so callers that already catch
    ``LookupError`` for "missing entity" can keep working unchanged,
    while specific call sites can pin to this class to distinguish
    "concurrent delete during update" from other lookups.
    """


class UserRepository(ABC):
    """Abstract interface for user data storage.

    Implement this interface to support different storage backends
    (SQLite)
    """

    @abstractmethod
    async def create_user(self, user: User, *, added_by: Actor | None = None, admit: Callable[[Any], Awaitable[object]] | None = None) -> User:
        """Create a new user.

        Args:
            user: User object to create
            added_by: Who added the person, recorded with the account
            admit: Asks in the creating transaction whether they still may

        Returns:
            Created User with ID assigned. ``email`` is the canonical
            (lowercase) stored form, which may differ in case from what was
            passed in -- implementations mutate the input ``user`` in place
            to reflect this rather than returning a fresh object.

        Raises:
            ValueError: If email already exists
        """
        raise NotImplementedError

    @abstractmethod
    async def create_first_admin(self, user: User) -> User | None:
        """Create *user* as the first admin, atomically.

        Implementations must read whether an admin has ever existed and insert
        in one serialized transaction: a check-then-create pair lets two
        concurrent first-boot requests both find an empty system.

        Returns:
            The created User, or None if an admin has ever existed.

        Raises:
            ValueError: If email already exists
        """
        raise NotImplementedError

    @abstractmethod
    async def get_user_by_id(self, user_id: str) -> User | None:
        """Get user by ID.

        Args:
            user_id: User UUID as string

        Returns:
            User if found, None otherwise
        """
        raise NotImplementedError

    @abstractmethod
    async def get_user_by_email(self, email: str) -> User | None:
        """Get user by email.

        Args:
            email: User email address

        Returns:
            User if found, None otherwise
        """
        raise NotImplementedError

    async def update_user(self, user: User) -> User:
        """Update an existing user.

        Args:
            user: User object with updated fields

        Returns:
            Updated User. ``email`` is the canonical (lowercase) stored
            form -- implementations mutate the input ``user`` in place to
            reflect this rather than returning a fresh object.

        Raises:
            UserNotFoundError: If no row exists for ``user.id``. This is
                a hard failure (not a no-op) so callers cannot mistake a
                concurrent-delete race for a successful update.
            ValueError: If the new email is already registered to another
                user, including one that committed after the caller's
                pre-check. Nothing is written.
        """
        raise NotImplementedError

    @abstractmethod
    async def rehash_password(self, user_id: str, *, expected_password_hash: str, expected_token_version: int, password_hash: str) -> User | None:
        """Upgrade only the hash if the verified credentials are still current.

        Return the write's account snapshot, or None for a stale/missing row.
        Never adopt a later session version by reloading after commit.
        """
        raise NotImplementedError

    @abstractmethod
    async def replace_password(
        self,
        user_id: str,
        password_hash: str,
        *,
        expected_password_hash: str | None = None,
        expected_token_version: int | None = None,
        new_email: str | None = None,
        needs_setup: bool | None = None,
    ) -> User | None:
        """Change credentials and atomically increment the persisted version.

        Interactive changes supply both expectations; operator resets omit
        them. Return the write's snapshot or None if its conditions no longer
        match. Preserve unrelated account fields and unchanged email casing.
        """
        raise NotImplementedError

    @abstractmethod
    async def count_users(self) -> int:
        """Return total number of registered users."""
        raise NotImplementedError

    @abstractmethod
    async def list_user_ids(self) -> list[str]:
        """Return every registered user ID in deterministic creation order."""
        raise NotImplementedError

    @abstractmethod
    async def list_users(self) -> list[User]:
        """Return all users ordered by creation (oldest first).

        Origin: admin user-list surface (RFC #4063 / #3462 gap 2). Volume is
        bounded by the deployment's user base; pagination can be added when a
        real deployment needs it.
        """
        raise NotImplementedError

    async def count_admin_users(self) -> int:
        """Return number of users with system_role == 'admin'."""
        raise NotImplementedError

    async def administrator_has_existed(self) -> bool:
        """Whether any account was ever stored as an administrator, whatever became of it."""
        raise NotImplementedError

    async def first_administrator(self) -> User | None:
        """Return the oldest administrator who is not deleted, one who is on before one who is off."""
        raise NotImplementedError

    async def record_local_sign_in(self, user_id: str, *, token_version: int) -> bool:
        """Record a password sign-in; False if the account is gone or its session version moved on."""
        raise NotImplementedError

    @abstractmethod
    async def get_user_by_oauth(self, provider: str, oauth_id: str) -> User | None:
        """Get user by OAuth provider and ID.

        Args:
            provider: OAuth provider name (e.g. 'github', 'google')
            oauth_id: User ID from the OAuth provider

        Returns:
            User if found, None otherwise
        """
        raise NotImplementedError
