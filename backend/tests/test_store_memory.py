import pytest

from printos.errors import BadRequest, StoreUnavailable
from printos.store import DuplicateFavourite, MemoryStore

PAGE = {"mime_type": "image/jpeg", "data": b"\xff\xd8\xff\xe0test"}


def one_page_scan(store, name="Scan"):
    return store.add_scan(name=name, pages=[dict(PAGE, side="front")], dpi=300,
                          colour="color", duplex="none")


def test_defaults_match_schema(memory_store):
    s = memory_store.settings()
    assert s["retention_hours"] == 48
    assert s["storage_limit_mb"] == 2048
    assert s["share_name"] == "PrintOS Office"


def test_retention_only_24_48_or_72(memory_store):
    memory_store.set_setting("retention_hours", 72)
    with pytest.raises(BadRequest):
        memory_store.set_setting("retention_hours", 12)


def test_unknown_setting_rejected(memory_store):
    with pytest.raises(BadRequest):
        memory_store.set_setting("printer_password", "x")


def test_scan_is_listed_with_counts(memory_store):
    scan = memory_store.add_scan(name="Invoice", pages=[
        dict(PAGE, side="front"), dict(PAGE, side="back")], dpi=300, colour="color",
        duplex="manual")
    assert scan["page_count"] == 2
    assert scan["size_bytes"] == 2 * len(PAGE["data"])
    listed = memory_store.list_scans()
    assert [s["id"] for s in listed] == [scan["id"]]
    assert listed[0]["pages"][0]["side"] == "front"


def test_expired_scan_is_never_served(memory_store, clock):
    scan = one_page_scan(memory_store)
    clock.advance(48 * 3600 + 1)
    assert memory_store.list_scans() == []
    assert memory_store.get_scan(scan["id"]) is None
    assert memory_store.get_page(scan["id"], 1) is None


def test_retention_setting_applies_to_new_scans(memory_store, clock):
    memory_store.set_setting("retention_hours", 24)
    scan = one_page_scan(memory_store)
    clock.advance(24 * 3600 - 1)
    assert memory_store.get_scan(scan["id"]) is not None
    clock.advance(2)
    assert memory_store.get_scan(scan["id"]) is None


def test_page_data_round_trips(memory_store):
    scan = one_page_scan(memory_store)
    mime, data = memory_store.get_page(scan["id"], 1)
    assert mime == "image/jpeg" and data == PAGE["data"]
    assert memory_store.get_page(scan["id"], 2) is None


def test_delete_removes_pages(memory_store):
    scan = one_page_scan(memory_store)
    assert memory_store.delete_scan(scan["id"])
    assert memory_store.get_page(scan["id"], 1) is None
    assert not memory_store.delete_scan(scan["id"])


def test_favourites_are_unique_by_address(memory_store):
    fav = memory_store.add_favourite("Sam", "sam@example.com")
    with pytest.raises(DuplicateFavourite):
        memory_store.add_favourite("Sam again", "SAM@example.com")
    assert memory_store.delete_favourite(fav["id"])
    assert memory_store.favourites() == []


def test_favourite_address_must_look_like_an_address(memory_store):
    # The database rejects this too; the API checks before it gets there.
    with pytest.raises(BadRequest):
        from printos.validation import check_email

        check_email("not an address")


def test_activity_is_kept_short(memory_store):
    for i in range(250):
        memory_store.add_activity(f"event {i}")
    rows = memory_store.recent_activity(500)
    assert len(rows) == 200
    assert rows[0]["text"] == "event 249"


def test_outage_raises_store_unavailable(memory_store):
    memory_store.down = True
    with pytest.raises(StoreUnavailable):
        memory_store.list_scans()
