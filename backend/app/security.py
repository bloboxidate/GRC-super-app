"""Password hashing, session tokens and login throttling (standard library only)."""
import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
MIN_PASSWORD_LENGTH = 10


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time check. A missing account is verified against a dummy hash so
    the response time doesn't reveal whether a username exists."""
    if not stored:
        stored = _DUMMY_HASH
        valid_format = False
    else:
        valid_format = True
    try:
        _, n, r, p, salt, digest = stored.split("$")
        candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(candidate.hex(), digest) and valid_format
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = hash_password("not-a-real-password-0")


def check_password_policy(password: str) -> None:
    """Raises ValueError with a sentence the user can act on."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValueError("Use at least one letter and one digit.")


def temporary_password() -> str:
    """A readable one-time password that satisfies the policy."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(12))
        try:
            check_password_policy(pw)
            return pw
        except ValueError:
            continue


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class LoginThrottle:
    """Locks a username after too many failed sign-ins. In memory, so it resets on
    restart and is per process: enough for a single instance, replace with a shared
    store (or rely on Keycloak) for several instances."""

    def __init__(self, max_failures: int = 5, window_seconds: int = 15 * 60, clock=time.monotonic):
        self.max_failures = max_failures
        self.window = window_seconds
        self.clock = clock
        self._failures: dict[str, list[float]] = defaultdict(list)

    def _recent(self, key: str) -> list[float]:
        now = self.clock()
        self._failures[key] = [t for t in self._failures[key] if now - t < self.window]
        return self._failures[key]

    def seconds_locked(self, key: str) -> int:
        recent = self._recent(key)
        if len(recent) < self.max_failures:
            return 0
        return max(1, int(self.window - (self.clock() - recent[0])))

    def failed(self, key: str) -> None:
        self._recent(key).append(self.clock())

    def succeeded(self, key: str) -> None:
        self._failures.pop(key, None)

    def reset(self) -> None:
        self._failures.clear()


throttle = LoginThrottle()
