"""Custom exceptions raised by the OS Security Service.

Joe (CLI & GUI) should catch PermissionDeniedError and AuthenticationError
to display clear alerts without crashing the OS simulation.
"""


class SecurityError(Exception):
    """Base exception for all Security Service errors."""


class AuthenticationError(SecurityError):
    """Raised on invalid credentials, expired sessions, or unauthenticated calls."""


class AccountLockedError(AuthenticationError):
    """Raised when an account is temporarily locked due to brute-force or AI alert."""


class PermissionDeniedError(SecurityError):
    """Raised when an authenticated user lacks role or resource permissions."""


class WeakPasswordError(SecurityError):
    """Raised when a password fails the system password strength policy."""


class UserAlreadyExistsError(SecurityError):
    """Raised when attempting to create a username that already exists."""


class UserNotFoundError(SecurityError):
    """Raised when referencing a user that does not exist."""


class ResourceNotFoundError(SecurityError):
    """Raised when modifying permissions on an unregistered resource."""
