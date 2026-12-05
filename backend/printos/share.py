"""One-time phone download links for a scan.

A link is valid for five minutes. It is retired when every page has been fetched, or when it
expires, whichever comes first. The tablet never downloads: the phone does, by scanning the QR
code shown on the tablet.
"""

from __future__ import annotations

import secrets
from typing import Callable

from .errors import NotFound


class ShareLinks:
    def __init__(self, clock: Callable[[], float], ttl_seconds: int = 300):
        self.clock = clock
        self.ttl = ttl_seconds
        self._links: dict[str, dict] = {}

    def create(self, scan_id: str, page_count: int) -> dict:
        self._prune()
        token = secrets.token_urlsafe(24)
        expires = self.clock() + self.ttl
        self._links[token] = {"scan_id": scan_id, "expires": expires,
                              "pages": set(), "total": page_count}
        return {"token": token, "expires_at": expires}

    def get(self, token: str) -> dict:
        self._prune()
        link = self._links.get(token)
        if link is None:
            raise NotFound("This link has expired or was already used.")
        return link

    def mark_page(self, token: str, page_no: int) -> None:
        link = self.get(token)
        link["pages"].add(page_no)
        if len(link["pages"]) >= link["total"]:
            self._links.pop(token, None)

    def _prune(self) -> None:
        now = self.clock()
        for token in [t for t, link in self._links.items() if link["expires"] <= now]:
            del self._links[token]
