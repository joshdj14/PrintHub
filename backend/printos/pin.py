"""The shared PIN: argon2id hash, wrong-PIN lockout, and unlocked sessions for the Recent screen."""

from __future__ import annotations

import re
import secrets
import time
from dataclasses import dataclass
from typing import Callable

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from .errors import BadRequest, Locked

_PIN_RE = re.compile(r"^[0-9]{4}$")
_hasher = PasswordHasher()


@dataclass
class VerifyResult:
    status: str  # "ok", "wrong", "locked", "not_set"
    attempts_left: int | None = None
    retry_after: int | None = None


def validate_pin(pin: str) -> None:
    if not isinstance(pin, str) or not _PIN_RE.match(pin):
        raise BadRequest("The PIN must be exactly four digits.")


class PinGuard:
    def __init__(self, store, clock: Callable[[], float] = time.time, max_failures: int = 5,
                 lock_seconds: int = 300, unlock_ttl_seconds: int = 300):
        self.store = store
        self.clock = clock
        self.max_failures = max_failures
        self.lock_seconds = lock_seconds
        self.unlock_ttl_seconds = unlock_ttl_seconds
        self._sessions: dict[str, float] = {}

    def is_set(self) -> bool:
        return bool(self.store.get_auth()["pin_hash"])

    def set_pin(self, pin: str) -> None:
        validate_pin(pin)
        auth = self.store.get_auth()
        if auth["pin_hash"]:
            raise BadRequest("A PIN is already set. Change it after unlocking.")
        self.store.save_auth({"pin_hash": _hasher.hash(pin), "failed_attempts": 0,
                              "locked_until": None})
        self.store.add_activity("PIN set")

    def change_pin(self, old_pin: str, new_pin: str) -> None:
        validate_pin(new_pin)
        result = self.verify(old_pin)
        if result.status != "ok":
            return self._raise_for(result)
        self.store.save_auth({"pin_hash": _hasher.hash(new_pin), "failed_attempts": 0,
                              "locked_until": None})
        self._sessions.clear()
        self.store.add_activity("PIN changed")

    def verify(self, pin: str) -> VerifyResult:
        validate_pin(pin)
        auth = self.store.get_auth()
        now = self.clock()
        if not auth["pin_hash"]:
            return VerifyResult("not_set")
        if auth["locked_until"] and auth["locked_until"] > now:
            return VerifyResult("locked", retry_after=int(auth["locked_until"] - now) + 1)
        try:
            _hasher.verify(auth["pin_hash"], pin)
            ok = True
        except (VerificationError, InvalidHashError):
            ok = False
        if ok:
            self.store.save_auth({"pin_hash": auth["pin_hash"], "failed_attempts": 0,
                                  "locked_until": None})
            return VerifyResult("ok")
        failures = auth["failed_attempts"] + 1
        if failures >= self.max_failures:
            self.store.save_auth({"pin_hash": auth["pin_hash"], "failed_attempts": 0,
                                  "locked_until": now + self.lock_seconds})
            self.store.add_activity("Recent locked after wrong PINs")
            return VerifyResult("locked", retry_after=self.lock_seconds)
        self.store.save_auth({"pin_hash": auth["pin_hash"], "failed_attempts": failures,
                              "locked_until": None})
        return VerifyResult("wrong", attempts_left=self.max_failures - failures)

    def unlock(self, pin: str) -> str:
        """Check the PIN and return a session token for the Recent screen, or raise."""
        result = self.verify(pin)
        if result.status != "ok":
            self._raise_for(result)
        token = secrets.token_urlsafe(24)
        self._sessions[token] = self.clock() + self.unlock_ttl_seconds
        return token

    def is_unlocked(self, token: str | None) -> bool:
        if not token:
            return False
        expires = self._sessions.get(token)
        if expires is None or expires <= self.clock():
            self._sessions.pop(token, None)
            return False
        return True

    def lock(self, token: str | None) -> None:
        if token:
            self._sessions.pop(token, None)

    @staticmethod
    def _raise_for(result: VerifyResult):
        if result.status == "locked":
            raise Locked(result.retry_after or 1)
        if result.status == "not_set":
            raise BadRequest("No PIN is set yet.")
        raise BadRequest(f"Wrong PIN. {result.attempts_left} tries left.")
