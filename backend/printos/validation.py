"""Input checks shared by the API. The database enforces the same rules as a second layer."""

from __future__ import annotations

import re

from .errors import BadRequest

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def check_email(value: str) -> str:
    if not isinstance(value, str) or len(value) > 254 or not _EMAIL_RE.match(value):
        raise BadRequest("That does not look like an email address.")
    return value


def check_name(value: str, label: str = "Name", limit: int = 80) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise BadRequest(f"{label} must be 1 to {limit} characters.")
    return value.strip()
