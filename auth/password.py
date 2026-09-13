import os
import hashlib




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
        100_000,
    )
    return digest.hex(), salt


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    """Verify a plaintext password against a stored hash + salt."""
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        100_000,
    )
    return digest.hex() == password_hash