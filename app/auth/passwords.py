"""Password hashing with scrypt from the standard library."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from threading import BoundedSemaphore

# One of the settings OWASP recommends for scrypt. Each hash needs 16 MB of memory.
_N, _R, _P = 2**14, 8, 5
# Many logins at once must not use up the memory of a small server.
_slots = BoundedSemaphore(2)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _slots:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${_scrypt(password, salt, _N, _R, _P).hex()}"


# Checked when the user does not exist, so that a login takes equally long either way.
_NOBODY = f"scrypt${_N}${_R}${_P}${'00' * 16}${'00' * 64}"


def verify_password(password: str, stored: str | None) -> bool:
    _, n, r, p, salt, expected = (stored or _NOBODY).split("$")
    actual = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p))
    return hmac.compare_digest(actual, bytes.fromhex(expected))
