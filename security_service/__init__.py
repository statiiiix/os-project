"""OS Security Service Package (Service #12 — Afifi)."""

from .ai_monitor import AISecurityMonitor, SecurityAnomalyDetector
from .exceptions import (
    AccountLockedError,
    AuthenticationError,
    PermissionDeniedError,
    ResourceNotFoundError,
    SecurityError,
    UserAlreadyExistsError,
    UserNotFoundError,
    WeakPasswordError,
)
from .mock_security import MockSecurityService
from .password_utils import PasswordAssessment, assess_password_strength
from .service import SecurityService

__all__ = [
    "SecurityService",
    "MockSecurityService",
    "AISecurityMonitor",
    "SecurityAnomalyDetector",
    "PasswordAssessment",
    "assess_password_strength",
    "SecurityError",
    "AuthenticationError",
    "AccountLockedError",
    "PermissionDeniedError",
    "WeakPasswordError",
    "UserAlreadyExistsError",
    "UserNotFoundError",
    "ResourceNotFoundError",
]
