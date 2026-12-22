"""Sandbox-related exceptions with structured error information."""

import sys


def capacity_retry_after_seconds(value: object) -> float | None:
    """Return a finite, nonnegative wait that can be serialized by tool and run clients."""
    if isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= sys.float_info.max:
        return float(value)
    return None


class SandboxError(Exception):
    """Base exception for all sandbox-related errors."""

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def __str__(self) -> str:
        if self.details:
            detail_str = ", ".join(f"{k}={v}" for k, v in self.details.items())
            return f"{self.message} ({detail_str})"
        return self.message


class SandboxNotFoundError(SandboxError):
    """Raised when a sandbox cannot be found or is not available."""

    def __init__(self, message: str = "Sandbox not found", sandbox_id: str | None = None):
        details = {"sandbox_id": sandbox_id} if sandbox_id else None
        super().__init__(message, details)
        self.sandbox_id = sandbox_id


class SandboxRuntimeError(SandboxError):
    """Raised when sandbox runtime is not available or misconfigured."""

    pass


class SandboxRuntimeAdmissionError(SandboxRuntimeError):
    """The owning host has not opened this exact provider's lifecycle."""


class SandboxRecoveryDeferredError(SandboxRuntimeError):
    """The next operation needs a verified sandbox runtime before it can proceed."""


class SandboxCommandError(SandboxError):
    """Raised when a command execution fails in the sandbox."""

    def __init__(self, message: str, command: str | None = None, exit_code: int | None = None):
        details = {}
        if command:
            details["command"] = command[:100] + "..." if len(command) > 100 else command
        if exit_code is not None:
            details["exit_code"] = exit_code
        super().__init__(message, details)
        self.command = command
        self.exit_code = exit_code


class SandboxFileError(SandboxError):
    """Raised when a file operation fails in the sandbox."""

    def __init__(self, message: str, path: str | None = None, operation: str | None = None):
        details = {}
        if path:
            details["path"] = path
        if operation:
            details["operation"] = operation
        super().__init__(message, details)
        self.path = path
        self.operation = operation


class SandboxPermissionError(SandboxFileError):
    """Raised when a permission error occurs during file operations."""

    pass


class SandboxFileNotFoundError(SandboxFileError):
    """Raised when a file or directory is not found."""

    pass


class SandboxCapacityExceededError(SandboxError):
    """Raised when the sandbox provider has no available capacity.

    The reason distinguishes occupied capacity from provider shutdown.
    The caller controls retry scheduling. DeerFlow does not retry automatically.

    This is an operational state, not a tool fault, and the two are told apart
    by type rather than by wording: ``tool_error_type`` is the category the
    tool-result contract stamps for anything raised out of a tool call, so a
    saturated deployment reaches the model as "wait", never as "that call
    failed, try it again". ``guidance`` replaces the generic retry advice with
    one sentence that says what is actually true. Both are read by
    ``deerflow.agents.middlewares`` off the exception object itself; nothing
    matches on the message text. ``run_stop_reason`` is the structured reason
    the run record carries when a refusal ends or shapes a turn: an ``error``
    run when it was raised before the model, and a ``success`` run when a lead
    agent's tool call was refused, no guard stopped the turn and none of the
    lead agent's later calls got a sandbox (a delegated task has its own).
    """

    CODE = "SANDBOX_CAPACITY_EXCEEDED"
    tool_error_type = "capacity"
    run_stop_reason = "sandbox_capacity_exceeded"

    def __init__(
        self,
        message: str = "All sandbox replica slots are in use",
        *,
        active: int = 0,
        warm: int = 0,
        reserved: int = 0,
        transitioning: int = 0,
        replicas: int = 0,
        retry_after_seconds: float = 5.0,
        reason: str = "capacity",
        guidance: str | None = None,
    ) -> None:
        details: dict[str, object] = {
            "code": self.CODE,
            "reason": reason,
            "replicas": replicas,
            "retryable": True,
            "retry_after_seconds": retry_after_seconds,
        }
        if active:
            details["active"] = active
        if warm:
            details["warm"] = warm
        if reserved:
            details["reserved"] = reserved
        if transitioning:
            details["transitioning"] = transitioning
        super().__init__(message, details)
        self.active = active
        self.warm = warm
        self.reserved = reserved
        self.transitioning = transitioning
        self.replicas = replicas
        self.retry_after_seconds = retry_after_seconds
        self.reason = reason
        self.guidance = guidance or (
            "This workspace is already running as much sandboxed work as it has room for, so no environment could be started for this call. "
            "Say so and continue with what you already have, or wait for the other work to finish; repeating the call now will not free a slot."
        )


class SandboxAuthorizationError(SandboxError):
    """Raised when the caller's role is denied sandbox execution.

    Phase 3 pluggable authorization: ``authorize("sandbox", "execute")`` is
    checked before sandbox acquisition. On deny this error propagates up
    through the tool's execution so the agent's tool-error handling converts
    it to a friendly ``ToolMessage`` ("sandbox not permitted for your role"),
    rather than crashing the run (RFC §9).
    """

    def __init__(
        self,
        message: str = "Sandbox execution is not permitted for your role",
        *,
        role: str | None = None,
    ) -> None:
        details = {"role": role} if role else None
        super().__init__(message, details)
        self.role = role


class RegexSearchTimeoutError(SandboxError):
    """A regex search used up its matching budget. No partial result is returned."""
