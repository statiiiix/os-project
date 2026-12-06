"""Secure password hashing and strength evaluation utilities.

Uses bcrypt when installed (preferred) with a transparent fallback to Python's
built-in hashlib.scrypt so teammates without third-party installs can still run
the Security Service seamlessly.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
from dataclasses import dataclass

try:
    import bcrypt as _bcrypt
    HAS_BCRYPT = True
except ImportError:
    _bcrypt = None
    HAS_BCRYPT = False


COMMON_PATTERNS = {
    "password",
    "123456",
    "12345678",
    "qwerty",
    "admin",
    "letmein",
    "welcome",
    "abc123",
    "iloveyou",
    "monkey",
}


@dataclass(frozen=True)
class PasswordAssessment:
    """Result of evaluating a password's strength."""
    score: int          # 0 to 100
    rating: str         # "weak", "medium", "strong"
    entropy_bits: float
    feedback: list[str]


def hash_password(password: str, rounds: int = 12) -> str:
    """Hash a plaintext password using salted bcrypt (or scrypt fallback)."""
    if not isinstance(password, str) or not password:
        raise ValueError("Password must be a non-empty string.")

    password_bytes = password.encode("utf-8")
    if HAS_BCRYPT:
        safe_rounds = max(4, min(rounds, 14))
        salt = _bcrypt.gensalt(rounds=safe_rounds)
        return _bcrypt.hashpw(password_bytes, salt).decode("utf-8")

    # Fallback: salted scrypt from standard library
    salt = secrets.token_hex(16)
    derived = hashlib.scrypt(
        password_bytes,
        salt=salt.encode("utf-8"),
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    ).hex()
    return f"scrypt${salt}${derived}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored hash in constant time."""
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False

    password_bytes = password.encode("utf-8")

    # Handle bcrypt hashes ($2a$, $2b$, $2y$)
    if stored_hash.startswith(("$2a$", "$2b$", "$2y$")):
        if not HAS_BCRYPT:
            raise RuntimeError(
                "Password hash uses bcrypt, but the 'bcrypt' library is not installed. "
                "Install it with: pip install bcrypt"
            )
        try:
            return _bcrypt.checkpw(password_bytes, stored_hash.encode("utf-8"))
        except ValueError:
            return False

    # Handle scrypt fallback hashes
    if stored_hash.startswith("scrypt$"):
        parts = stored_hash.split("$")
        if len(parts) != 3:
            return False
        _, salt, expected_hex = parts
        derived = hashlib.scrypt(
            password_bytes,
            salt=salt.encode("utf-8"),
            n=2**14,
            r=8,
            p=1,
            dklen=32,
        ).hex()
        return hmac.compare_digest(derived, expected_hex)

    return False


def generate_session_token(nbytes: int = 32) -> str:
    """Generate a cryptographically secure random session token."""
    return secrets.token_hex(nbytes)


def _shannon_entropy(text: str) -> float:
    if not text:
        return 0.0
    freq: dict[str, int] = {}
    for ch in text:
        freq[ch] = freq.get(ch, 0) + 1
    length = len(text)
    entropy_per_char = -sum((c / length) * math.log2(c / length) for c in freq.values())
    return entropy_per_char * length


def assess_password_strength(password: str) -> PasswordAssessment:
    """Score password strength (0-100) using entropy and pattern heuristics."""
    feedback: list[str] = []
    if not password:
        return PasswordAssessment(0, "weak", 0.0, ["Password cannot be empty."])

    score = 0
    length = len(password)
    entropy = round(_shannon_entropy(password), 2)

    # Length contribution (up to 35 pts)
    if length >= 12:
        score += 35
    elif length >= 8:
        score += 22
    elif length >= 6:
        score += 10
        feedback.append("Use at least 8 characters.")
    else:
        feedback.append("Password is too short (minimum 8 characters recommended).")

    # Character diversity (up to 40 pts)
    has_lower = bool(re.search(r"[a-z]", password))
    has_upper = bool(re.search(r"[A-Z]", password))
    has_digit = bool(re.search(r"\d", password))
    has_symbol = bool(re.search(r"[^a-zA-Z0-9]", password))

    classes = sum([has_lower, has_upper, has_digit, has_symbol])
    score += classes * 10
    if not has_upper:
        feedback.append("Add uppercase letters.")
    if not has_lower:
        feedback.append("Add lowercase letters.")
    if not has_digit:
        feedback.append("Add numbers.")
    if not has_symbol:
        feedback.append("Add special characters (e.g., !@#$%).")

    # Entropy bonus (up to 25 pts)
    if entropy >= 45:
        score += 25
    elif entropy >= 30:
        score += 15
    elif entropy >= 20:
        score += 8

    # Penalties for common/predictable patterns
    lowered = password.lower()
    if any(pat in lowered for pat in COMMON_PATTERNS):
        score -= 35
        feedback.append("Avoid common words or leaked password patterns.")

    if re.search(r"(.)\1{2,}", password):
        score -= 10
        feedback.append("Avoid repeated characters (e.g., 'aaa', '111').")

    score = max(0, min(100, score))
    if score >= 70:
        rating = "strong"
    elif score >= 45:
        rating = "medium"
    else:
        rating = "weak"

    return PasswordAssessment(
        score=score,
        rating=rating,
        entropy_bits=entropy,
        feedback=feedback,
    )
