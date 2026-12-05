"""One-time phone upload links for printing from the tablet UI.

A link works once, expires after five minutes, and carries the print options chosen on the
tablet. The uploaded file lives in RAM only and is deleted after it has been handed to the
printer (see app.py).
"""

from __future__ import annotations

import secrets
from typing import Any, Callable

from .errors import BadRequest

ALLOWED_TYPES = {
    b"%PDF-": "application/pdf",
    b"\xff\xd8\xff": "image/jpeg",
    b"\x89PNG\r\n\x1a\n": "image/png",
}


def sniff_type(data: bytes) -> str:
    """Identify the file from its first bytes. The browser's file name is not trusted."""
    for magic, mime in ALLOWED_TYPES.items():
        if data.startswith(magic):
            return mime
    raise BadRequest("Only PDF, JPEG and PNG files can be printed.")


class PhoneUploads:
    def __init__(self, clock: Callable[[], float], ttl_seconds: int = 300):
        self.clock = clock
        self.ttl = ttl_seconds
        self._links: dict[str, dict[str, Any]] = {}

    def create(self, options: dict[str, Any]) -> dict[str, Any]:
        self._prune()
        token = secrets.token_urlsafe(24)
        expires = self.clock() + self.ttl
        self._links[token] = {"options": options, "expires": expires}
        return {"token": token, "expires_at": expires}

    def peek(self, token: str) -> dict[str, Any]:
        """Check the link without using it, so a bad file does not burn the link."""
        self._prune()
        link = self._links.get(token)
        if link is None or link["expires"] <= self.clock():
            raise BadRequest("This upload link has expired or was already used. Make a new one.")
        return link["options"]

    def take(self, token: str) -> dict[str, Any]:
        """Use the link. It cannot be used again, whether or not the upload succeeds."""
        self._prune()
        link = self._links.pop(token, None)
        if link is None or link["expires"] <= self.clock():
            raise BadRequest("This upload link has expired or was already used. Make a new one.")
        return link["options"]

    def _prune(self) -> None:
        now = self.clock()
        for token in [t for t, link in self._links.items() if link["expires"] <= now]:
            del self._links[token]

    def __len__(self) -> int:
        self._prune()
        return len(self._links)
