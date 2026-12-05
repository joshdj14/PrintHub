"""Persistent data: recent scans, favourites, settings, activity and the PIN record.

Two implementations with the same behaviour:

* PostgresStore talks to the home server. Used in production.
* MemoryStore keeps everything in RAM. Used by the tests, and it can simulate an outage.

Expiry follows server/schema.sql: a scan is visible only while expires_at > now.
"""

from __future__ import annotations

import copy
import uuid
from typing import Any, Callable

from .errors import BadRequest, StoreUnavailable

DEFAULT_SETTINGS: dict[str, Any] = {
    "retention_hours": 48,
    "storage_limit_mb": 2048,
    "share_name": "PrintOS Office",
}
ALLOWED_RETENTION_HOURS = (24, 48, 72)


class DuplicateFavourite(BadRequest):
    pass


def _validate_setting(key: str, value: Any) -> Any:
    if key not in DEFAULT_SETTINGS:
        raise BadRequest(f"Unknown setting: {key}")
    if key == "retention_hours":
        if value not in ALLOWED_RETENTION_HOURS:
            raise BadRequest("retention_hours must be 24, 48 or 72")
    elif key == "storage_limit_mb":
        if not isinstance(value, int) or not 100 <= value <= 102400:
            raise BadRequest("storage_limit_mb must be between 100 and 102400")
    elif key == "share_name":
        if not isinstance(value, str) or not 1 <= len(value) <= 80:
            raise BadRequest("share_name must be 1 to 80 characters")
    return value


class MemoryStore:
    """In-memory store with the same rules as the database. `down = True` simulates an outage."""

    def __init__(self, clock: Callable[[], float]):
        self.clock = clock
        self.down = False
        self._scans: dict[str, dict[str, Any]] = {}
        self._settings: dict[str, Any] = copy.deepcopy(DEFAULT_SETTINGS)
        self._favourites: list[dict[str, Any]] = []
        self._next_favourite_id = 1
        self._auth: dict[str, Any] = {"pin_hash": None, "failed_attempts": 0, "locked_until": None}
        self._activity: list[dict[str, Any]] = []

    def _check(self) -> None:
        if self.down:
            raise StoreUnavailable("The home server is not reachable.")

    def ping(self) -> None:
        self._check()

    # --- scans

    def add_scan(self, *, name: str, pages: list[dict[str, Any]], dpi: int | None,
                 colour: str | None, duplex: str) -> dict[str, Any]:
        self._check()
        now = self.clock()
        scan_id = str(uuid.uuid4())
        expires = now + int(self._settings["retention_hours"]) * 3600
        stored = []
        for index, page in enumerate(pages, start=1):
            stored.append({"page_no": index, "side": page.get("side"), "mime_type": page["mime_type"],
                           "data": bytes(page["data"])})
        self._scans[scan_id] = {
            "id": scan_id, "name": name, "created_at": now, "expires_at": expires,
            "format": "jpg", "resolution_dpi": dpi, "colour_mode": colour, "duplex": duplex,
            "pages": stored,
        }
        return self._summary(self._scans[scan_id])

    @staticmethod
    def _summary(scan: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": scan["id"], "name": scan["name"], "created_at": scan["created_at"],
            "expires_at": scan["expires_at"], "format": scan["format"],
            "resolution_dpi": scan["resolution_dpi"], "colour_mode": scan["colour_mode"],
            "duplex": scan["duplex"],
            "page_count": len(scan["pages"]),
            "size_bytes": sum(len(p["data"]) for p in scan["pages"]),
            "pages": [{"page_no": p["page_no"], "side": p["side"], "mime_type": p["mime_type"]}
                      for p in scan["pages"]],
        }

    def _live(self, scan_id: str) -> dict[str, Any] | None:
        scan = self._scans.get(scan_id)
        if scan is None or scan["expires_at"] <= self.clock():
            return None
        return scan

    def list_scans(self) -> list[dict[str, Any]]:
        self._check()
        live = [s for s in self._scans.values() if s["expires_at"] > self.clock()]
        live.sort(key=lambda s: s["created_at"], reverse=True)
        return [self._summary(s) for s in live]

    def get_scan(self, scan_id: str) -> dict[str, Any] | None:
        self._check()
        scan = self._live(scan_id)
        return self._summary(scan) if scan else None

    def get_page(self, scan_id: str, page_no: int) -> tuple[str, bytes] | None:
        self._check()
        scan = self._live(scan_id)
        if scan is None:
            return None
        for page in scan["pages"]:
            if page["page_no"] == page_no:
                return page["mime_type"], page["data"]
        return None

    def delete_scan(self, scan_id: str) -> bool:
        self._check()
        return self._scans.pop(scan_id, None) is not None

    # --- settings

    def settings(self) -> dict[str, Any]:
        self._check()
        return dict(self._settings)

    def set_setting(self, key: str, value: Any) -> None:
        self._check()
        self._settings[key] = _validate_setting(key, value)

    # --- favourites

    def favourites(self) -> list[dict[str, Any]]:
        self._check()
        return sorted((dict(f) for f in self._favourites), key=lambda f: f["name"].lower())

    def add_favourite(self, name: str, email: str) -> dict[str, Any]:
        self._check()
        if any(f["email"].lower() == email.lower() for f in self._favourites):
            raise DuplicateFavourite("That address is already a favourite.")
        row = {"id": self._next_favourite_id, "name": name, "email": email}
        self._next_favourite_id += 1
        self._favourites.append(row)
        return dict(row)

    def delete_favourite(self, favourite_id: int) -> bool:
        self._check()
        before = len(self._favourites)
        self._favourites = [f for f in self._favourites if f["id"] != favourite_id]
        return len(self._favourites) != before

    # --- PIN record

    def get_auth(self) -> dict[str, Any]:
        self._check()
        return dict(self._auth)

    def save_auth(self, auth: dict[str, Any]) -> None:
        self._check()
        self._auth = dict(auth)

    # --- activity

    def add_activity(self, text: str) -> None:
        self._check()
        self._activity.append({"id": len(self._activity) + 1, "at": self.clock(), "text": text[:300]})
        del self._activity[:-200]

    def recent_activity(self, limit: int = 20) -> list[dict[str, Any]]:
        self._check()
        return [dict(a) for a in reversed(self._activity[-limit:])]


class PostgresStore:
    """The home server. Every call opens a short TLS connection as the printos_app role."""

    def __init__(self, dsn: str, ca_file: str | None = None):
        import psycopg  # imported here so the tests run without the driver installed

        self._psycopg = psycopg
        self._dsn = dsn
        self._ca_file = ca_file

    def _connect(self):
        kwargs: dict[str, Any] = {"connect_timeout": 5}
        if self._ca_file:
            kwargs["sslrootcert"] = self._ca_file
        try:
            return self._psycopg.connect(self._dsn, **kwargs)
        except self._psycopg.OperationalError as err:
            raise StoreUnavailable("The home server is not reachable.") from err

    def _run(self, work):
        conn = self._connect()
        try:
            with conn:
                with conn.cursor() as cur:
                    return work(cur)
        except self._psycopg.OperationalError as err:
            raise StoreUnavailable("The home server is not reachable.") from err
        finally:
            conn.close()

    def ping(self) -> None:
        self._run(lambda cur: cur.execute("SELECT 1"))

    # --- scans

    def add_scan(self, *, name: str, pages: list[dict[str, Any]], dpi: int | None,
                 colour: str | None, duplex: str) -> dict[str, Any]:
        def work(cur):
            cur.execute(
                "INSERT INTO scans (name, format, resolution_dpi, colour_mode, duplex) "
                "VALUES (%s, 'jpg', %s, %s, %s) RETURNING id",
                (name, dpi, colour, duplex))
            scan_id = cur.fetchone()[0]
            for index, page in enumerate(pages, start=1):
                cur.execute(
                    "INSERT INTO scan_pages (scan_id, page_no, side, mime_type, data) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (scan_id, index, page.get("side"), page["mime_type"], bytes(page["data"])))
            return str(scan_id)

        scan_id = self._run(work)
        return self.get_scan(scan_id)

    _SCAN_COLUMNS = ("id, name, created_at, expires_at, format, resolution_dpi, colour_mode, "
                     "duplex, page_count, size_bytes")

    def _scan_row(self, row) -> dict[str, Any]:
        keys = ("id", "name", "created_at", "expires_at", "format", "resolution_dpi",
                "colour_mode", "duplex", "page_count", "size_bytes")
        scan = dict(zip(keys, row))
        scan["id"] = str(scan["id"])
        # Same units as MemoryStore: seconds since the epoch.
        scan["created_at"] = scan["created_at"].timestamp()
        scan["expires_at"] = scan["expires_at"].timestamp()
        scan["pages"] = []
        return scan

    def list_scans(self) -> list[dict[str, Any]]:
        def work(cur):
            cur.execute(f"SELECT {self._SCAN_COLUMNS} FROM scans WHERE expires_at > now() "
                        "ORDER BY created_at DESC")
            scans = [self._scan_row(r) for r in cur.fetchall()]
            for scan in scans:
                scan["pages"] = self._pages(cur, scan["id"])
            return scans

        return self._run(work)

    @staticmethod
    def _pages(cur, scan_id: str) -> list[dict[str, Any]]:
        cur.execute("SELECT page_no, side, mime_type FROM scan_pages WHERE scan_id = %s "
                    "ORDER BY page_no", (scan_id,))
        return [{"page_no": p, "side": s, "mime_type": m} for p, s, m in cur.fetchall()]

    def get_scan(self, scan_id: str) -> dict[str, Any] | None:
        def work(cur):
            cur.execute(f"SELECT {self._SCAN_COLUMNS} FROM scans "
                        "WHERE id = %s AND expires_at > now()", (scan_id,))
            row = cur.fetchone()
            if row is None:
                return None
            scan = self._scan_row(row)
            scan["pages"] = self._pages(cur, scan["id"])
            return scan

        return self._run(work)

    def get_page(self, scan_id: str, page_no: int) -> tuple[str, bytes] | None:
        def work(cur):
            cur.execute(
                "SELECT p.mime_type, p.data FROM scan_pages p JOIN scans s ON s.id = p.scan_id "
                "WHERE p.scan_id = %s AND p.page_no = %s AND s.expires_at > now()",
                (scan_id, page_no))
            row = cur.fetchone()
            return (row[0], bytes(row[1])) if row else None

        return self._run(work)

    def delete_scan(self, scan_id: str) -> bool:
        def work(cur):
            cur.execute("DELETE FROM scans WHERE id = %s AND expires_at > now()", (scan_id,))
            return cur.rowcount == 1

        return self._run(work)

    # --- settings

    def settings(self) -> dict[str, Any]:
        def work(cur):
            cur.execute("SELECT key, value FROM settings")
            return {k: v for k, v in cur.fetchall()}

        values = dict(DEFAULT_SETTINGS)
        values.update(self._run(work))
        return values

    def set_setting(self, key: str, value: Any) -> None:
        value = _validate_setting(key, value)

        def work(cur):
            import json

            cur.execute(
                "INSERT INTO settings (key, value, updated_at) VALUES (%s, %s::jsonb, now()) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                (key, json.dumps(value)))

        self._run(work)

    # --- favourites

    def favourites(self) -> list[dict[str, Any]]:
        def work(cur):
            cur.execute("SELECT id, name, email FROM favourites ORDER BY lower(name)")
            return [{"id": i, "name": n, "email": e} for i, n, e in cur.fetchall()]

        return self._run(work)

    def add_favourite(self, name: str, email: str) -> dict[str, Any]:
        def work(cur):
            cur.execute("SELECT 1 FROM favourites WHERE lower(email) = lower(%s)", (email,))
            if cur.fetchone():
                raise DuplicateFavourite("That address is already a favourite.")
            cur.execute("INSERT INTO favourites (name, email) VALUES (%s, %s) RETURNING id",
                        (name, email))
            return {"id": cur.fetchone()[0], "name": name, "email": email}

        return self._run(work)

    def delete_favourite(self, favourite_id: int) -> bool:
        def work(cur):
            cur.execute("DELETE FROM favourites WHERE id = %s", (favourite_id,))
            return cur.rowcount == 1

        return self._run(work)

    # --- PIN record

    def get_auth(self) -> dict[str, Any]:
        def work(cur):
            cur.execute("SELECT pin_hash, failed_attempts, locked_until, "
                        "EXTRACT(EPOCH FROM now())::float8 FROM auth WHERE id = 1")
            return cur.fetchone()

        row = self._run(work)
        if row is None:
            raise StoreUnavailable("The PIN record is missing on the home server.")
        return {"pin_hash": row[0], "failed_attempts": row[1],
                "locked_until": row[2].timestamp() if row[2] else None,
                "server_now": row[3]}

    def save_auth(self, auth: dict[str, Any]) -> None:
        def work(cur):
            locked = auth.get("locked_until")
            cur.execute(
                "UPDATE auth SET pin_hash = %s, failed_attempts = %s, "
                "locked_until = to_timestamp(%s) WHERE id = 1",
                (auth["pin_hash"], auth["failed_attempts"], locked))

        self._run(work)

    # --- activity

    def add_activity(self, text: str) -> None:
        def work(cur):
            cur.execute("INSERT INTO activity (text) VALUES (%s)", (text[:300],))

        self._run(work)

    def recent_activity(self, limit: int = 20) -> list[dict[str, Any]]:
        def work(cur):
            cur.execute("SELECT id, EXTRACT(EPOCH FROM at)::float8, text FROM activity "
                        "ORDER BY id DESC LIMIT %s", (limit,))
            return [{"id": i, "at": t, "text": x} for i, t, x in cur.fetchall()]

        return self._run(work)

