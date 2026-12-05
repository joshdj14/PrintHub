"""Scans waiting for the home server, kept in RAM with a hard size cap.

When the home server is unreachable, a finished scan waits here. The spool is flushed to the
server at the next request that finds it reachable. A reboot of the print server loses it,
which is the trade-off decision 17 accepts.
"""

from __future__ import annotations

from typing import Any

from .errors import PrintOSError, StoreUnavailable


class SpoolFull(PrintOSError):
    status = 507


class ScanSpool:
    def __init__(self, limit_bytes: int):
        self.limit = limit_bytes
        self._items: dict[str, dict[str, Any]] = {}
        self.used = 0

    def __len__(self) -> int:
        return len(self._items)

    def add(self, record: dict[str, Any]) -> None:
        size = sum(len(p["data"]) for p in record["pages"])
        if self.used + size > self.limit:
            raise SpoolFull("Waiting scans are full. The home server must come back before "
                            "more scans can be kept.")
        record = dict(record, size_bytes=size)
        self._items[record["id"]] = record
        self.used += size

    def get(self, scan_id: str) -> dict[str, Any] | None:
        return self._items.get(scan_id)

    def remove(self, scan_id: str) -> None:
        item = self._items.pop(scan_id, None)
        if item is not None:
            self.used -= item["size_bytes"]

    def summaries(self) -> list[dict[str, Any]]:
        out = []
        for item in self._items.values():
            out.append({
                "id": item["id"], "name": item["name"], "created_at": item["created_at"],
                "expires_at": None, "format": "jpg", "resolution_dpi": item["dpi"],
                "colour_mode": item["colour"], "duplex": item["duplex"],
                "page_count": len(item["pages"]), "size_bytes": item["size_bytes"],
                "pages": [{"page_no": p["page_no"], "side": p["side"],
                           "mime_type": p["mime_type"]} for p in item["pages"]],
                "waiting": True,
            })
        return out

    def flush(self, store) -> int:
        """Save every waiting scan to the server. Stops at the first failure. Returns the count saved."""
        saved = 0
        for scan_id in list(self._items):
            item = self._items[scan_id]
            try:
                store.add_scan(name=item["name"], pages=item["pages"], dpi=item["dpi"],
                               colour=item["colour"], duplex=item["duplex"])
            except StoreUnavailable:
                break
            self.remove(scan_id)
            saved += 1
        return saved
