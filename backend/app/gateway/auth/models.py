"""User Pydantic models for authentication."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, EmailStr, Field


def _utc_now() -> datetime:
    """Return current UTC time (timezone-aware)."""
    return datetime.now(UTC)


class User(BaseModel):
    """Internal user representation."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(default_factory=uuid4, description="Primary key")
    email: EmailStr = Field(..., description="Unique email address")
    display_name: str | None = Field(None, max_length=200, repr=False)
    display_name_search: str | None = Field(None, exclude=True, repr=False)
    password_hash: str | None = Field(None, description="bcrypt hash, nullable for OAuth users")
    # Plain string on purpose: the DB column is String(16) and the RBAC
    # provider accepts arbitrary configured role names (RFC #4063 gap 2 —
    # custom roles must be assignable to authenticated users). "admin"/"user"
    # remain the built-ins; the admin role-assignment API validates any other
    # value against the provider's configured roles.
    system_role: str = Field(default="user", min_length=1)
    created_at: datetime = Field(default_factory=_utc_now)

    # OAuth linkage (optional)
    oauth_provider: str | None = Field(None, description="e.g. 'github', 'google'")
    oauth_id: str | None = Field(None, description="User ID from OAuth provider")
    oauth_issuer: str | None = Field(None, description="Issuer URL the account was created under; None on accounts linked before it was recorded")

    # Auth lifecycle
    needs_setup: bool = Field(default=False, description="True when a reset account must complete setup")
    token_version: int = Field(default=0, description="Incremented on password change to invalidate old JWTs")
    last_sign_in_at: datetime | None = Field(None, description="When the account last signed in; None if never, or if its sign-ins were not recorded then")
    sign_ins_recorded: bool = Field(True, exclude=True, repr=False, description="False on accounts from before every sign-in was recorded: without a time, whether they signed in is unknown")
    email_released_from: str | None = Field(
        None, description="The address this account held before the deployer released it; None while its email is its own. Not an EmailStr: it records what was, and a legacy row may hold an address the validator would now refuse"
    )
    released_at: datetime | None = Field(None, description="When the deployer released this account's seat; None while the account holds it")
    # Derived at every read from ``disabled_identities`` (the account's
    # issuer and subject have a row there); never stored on the user row.
    disabled_at: datetime | None = Field(None, description="When the deployer turned the account off; None while it is on")
    # Derived at every read from ``role_limits`` like ``disabled_at``; the
    # role above is already held at it. A plain string on purpose: a value
    # this model refused would raise on every read and lock the account out.
    role_limit: str | None = Field(None, description="The highest role the deployer lets this account's identity hold; None while no limit holds")


class UserResponse(BaseModel):
    """Response model for user info endpoint."""

    id: str
    email: str
    name: str | None = None
    system_role: str = Field(..., min_length=1)
    # No ``disabled`` flag: HartMesh refuses a disabled account at sign-in, so
    # every /me answer would report false, and the upstream admin user list
    # that read it is not adopted. frontend-hm's synthetic user pins this shape.
    needs_setup: bool = False
    oauth_provider: str | None = Field(None, description="OAuth/SSO provider ID if the user logged in via SSO (e.g. 'keycloak')")
    permissions: list[str] | None = Field(
        None,
        description=("Effective route permissions granted to this credential (RFC #4063 Phase 4). Only GET /api/v1/auth/me resolves them; credential-creation responses leave it None."),
    )
