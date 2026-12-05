"""Integration tests against the home server database (server/schema.sql).

Run on the print server with the same app role it uses in production:

    PRINTOS_TEST_DB_URL='host=192.168.0.50 dbname=printos user=printos_app password=... sslmode=verify-full'
    PRINTOS_TEST_DB_CA_FILE=/etc/printos/server.crt
    pytest -m db

Every test removes what it created. The app role cannot insert already-expired scans (row-level
security blocks it), so expiry by time is tested in test_store_memory.py, and the database's own
expiry job is tested by server/native/check.sh.
"""

import pytest

from printos.errors import BadRequest
from printos.store import DuplicateFavourite

pytestmark = pytest.mark.db

PAGE = {"mime_type": "image/jpeg", "data": b"\xff\xd8\xff\xe0 db-test"}


@pytest.fixture
def cleanup(db_store):
    created_scans: list[str] = []
    created_favs: list[int] = []
    original = db_store.settings()
    yield created_scans, created_favs
    for scan_id in created_scans:
        db_store.delete_scan(scan_id)
    for fav_id in created_favs:
        db_store.delete_favourite(fav_id)
    db_store.set_setting("retention_hours", original["retention_hours"])
    db_store.set_setting("storage_limit_mb", original["storage_limit_mb"])


def test_scan_round_trip(db_store, cleanup):
    scans, _ = cleanup
    scan = db_store.add_scan(name="db-test invoice",
                             pages=[dict(PAGE, side="front"), dict(PAGE, side="back")],
                             dpi=300, colour="color", duplex="manual")
    scans.append(scan["id"])
    assert scan["page_count"] == 2
    assert scan["size_bytes"] == 2 * len(PAGE["data"])
    assert scan["expires_at"] > scan["created_at"]
    mime, data = db_store.get_page(scan["id"], 2)
    assert mime == "image/jpeg" and data == PAGE["data"]
    assert db_store.get_page(scan["id"], 3) is None


def test_expiry_follows_retention_setting(db_store, cleanup):
    scans, _ = cleanup
    db_store.set_setting("retention_hours", 24)
    short = db_store.add_scan(name="db-test short", pages=[dict(PAGE, side=None)], dpi=300,
                              colour="gray", duplex="none")
    scans.append(short["id"])
    db_store.set_setting("retention_hours", 72)
    long = db_store.add_scan(name="db-test long", pages=[dict(PAGE, side=None)], dpi=300,
                             colour="gray", duplex="none")
    scans.append(long["id"])
    assert long["expires_at"] - short["expires_at"] > 40 * 3600


def test_list_is_newest_first(db_store, cleanup):
    scans, _ = cleanup
    first = db_store.add_scan(name="db-test first", pages=[dict(PAGE, side=None)], dpi=300,
                              colour="bw", duplex="none")
    scans.append(first["id"])
    second = db_store.add_scan(name="db-test second", pages=[dict(PAGE, side=None)], dpi=300,
                               colour="bw", duplex="none")
    scans.append(second["id"])
    ids = [s["id"] for s in db_store.list_scans()]
    assert ids.index(second["id"]) < ids.index(first["id"])


def test_delete_removes_pages(db_store, cleanup):
    scans, _ = cleanup
    scan = db_store.add_scan(name="db-test delete", pages=[dict(PAGE, side=None)], dpi=300,
                             colour="bw", duplex="none")
    assert db_store.delete_scan(scan["id"])
    assert db_store.get_scan(scan["id"]) is None
    assert db_store.get_page(scan["id"], 1) is None


def test_favourites_unique_ignoring_case(db_store, cleanup):
    _, favs = cleanup
    fav = db_store.add_favourite("db-test Sam", "db-test-sam@example.com")
    favs.append(fav["id"])
    with pytest.raises(DuplicateFavourite):
        db_store.add_favourite("db-test again", "DB-TEST-SAM@example.com")


def test_settings_reject_bad_values_before_the_database(db_store):
    with pytest.raises(BadRequest):
        db_store.set_setting("retention_hours", 12)


def test_pin_record_round_trip(db_store):
    before = db_store.get_auth()
    db_store.save_auth({"pin_hash": before["pin_hash"], "failed_attempts": 2,
                        "locked_until": None})
    assert db_store.get_auth()["failed_attempts"] == 2
    db_store.save_auth({"pin_hash": before["pin_hash"], "failed_attempts": before["failed_attempts"],
                        "locked_until": None})


def test_activity_is_written(db_store):
    db_store.add_activity("db-test activity")
    assert any(a["text"] == "db-test activity" for a in db_store.recent_activity(50))
