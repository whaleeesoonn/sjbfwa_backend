import os
import ast
import hmac
import hashlib

PBKDF2_ITERATIONS = 100_000
PASSWORD_SCHEME = "pbkdf2_sha256"


def hash_password(password: str, salt: str = None) -> tuple[str, str]:
    """Hash a password using PBKDF2-HMAC (SHA-256) with a random salt.

    Returns a tuple of (password_hash, salt) both as hex strings.
    """
    if salt is None:
        salt = os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return digest.hex(), salt


def hash_member_password(password: str) -> str:
    """Return a self-contained member password hash (scheme$iterations$salt$hash)."""
    digest, salt = hash_password(password)
    return f"{PASSWORD_SCHEME}${PBKDF2_ITERATIONS}${salt}${digest}"


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    """Verify a plaintext password against a stored hash + salt."""
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return hmac.compare_digest(digest.hex(), password_hash)


def verify_member_password(password: str, stored_hash: str) -> bool:
    """Verify a member password against the stored hash format.

    Supports the current self-contained format and the legacy tuple string
    written by earlier versions of the member creation route.
    """
    stored = str(stored_hash or "")

    if stored.startswith(f"{PASSWORD_SCHEME}$"):
        try:
            _, iterations, salt, digest = stored.split("$", 3)
            computed = hashlib.pbkdf2_hmac(
                "sha256",
                password.encode("utf-8"),
                salt.encode("utf-8"),
                int(iterations),
            ).hex()
            return hmac.compare_digest(computed, digest)
        except (TypeError, ValueError):
            return False

    if stored.startswith("(") and stored.endswith(")"):
        try:
            legacy_hash, legacy_salt = ast.literal_eval(stored)
        except (SyntaxError, ValueError):
            return False

        if isinstance(legacy_hash, str) and isinstance(legacy_salt, str):
            return verify_password(password, legacy_hash, legacy_salt)

    return False


def is_legacy_member_hash(stored_hash: str) -> bool:
    stored = str(stored_hash or "")
    return stored.startswith("(") and stored.endswith(")")
