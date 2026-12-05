import re

import pytest
from fastapi.testclient import TestClient

from printos.app import create_app
from printos.config import Settings
from printos.store import MemoryStore

from .fakes import RecordingMailer, ScriptedPrinter

PDF = b"%PDF-1.4\n% test document\n"


@pytest.fixture
def world(clock):
    store = MemoryStore(clock)
    printer = ScriptedPrinter()
    mailer = RecordingMailer()
    app = create_app(Settings(upload_limit_bytes=1024 * 1024), store=store, printer=printer,
                     mailer=mailer, clock=clock, network_name=lambda: "TestNet")
    client = TestClient(app)
    return {"client": client, "store": store, "printer": printer, "mailer": mailer,
            "clock": clock}


def set_pin_and_unlock(client, pin="4821"):
    assert client.post("/api/pin/set", json={"pin": pin}).status_code == 200
    token = client.post("/api/pin/unlock", json={"pin": pin}).json()["token"]
    return {"X-Unlock": token}


def scan_one(client, **body):
    body = {"source": "glass", "colour": "color", "dpi": 300, "duplex": "none", **body}
    resp = client.post("/api/scan", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------- headers and basics

def test_every_response_says_no_store(world):
    client = world["client"]
    for resp in [client.get("/api/health"), client.get("/api/status"),
                 client.get("/api/scans"), client.get("/nope")]:
        assert "no-store" in resp.headers["cache-control"], resp.url


def test_no_service_worker_is_served(world):
    assert world["client"].get("/sw.js").status_code == 404
    assert world["client"].get("/service-worker.js").status_code == 404


def test_content_security_policy_and_nosniff(world):
    resp = world["client"].get("/api/health")
    assert "default-src 'self'" in resp.headers["content-security-policy"]
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_health_and_status(world):
    client = world["client"]
    assert client.get("/api/health").json()["ok"] is True
    status = client.get("/api/status").json()
    assert status["printer"]["feeder_loaded"] is True
    assert status["server"] == {"reachable": True, "waiting_scans": 0}
    assert status["network"] == "TestNet"


def test_capabilities_and_supplies_pass_through(world):
    client = world["client"]
    assert client.get("/api/capabilities").json()["scanner"]["feeder"] is True
    assert client.get("/api/supplies").json()["supplies"][0]["level"] == 50


# ---------------------------------------------------------------- scanning

def test_single_sided_scan_then_preview_needs_the_scan_token(world):
    client = world["client"]
    world["printer"].next_pages = [[b"\xff\xd8\xff one"]]
    result = scan_one(client)
    scan_id, token = result["scan"]["id"], result["scan_token"]
    assert result["stage"] == "done" and result["scan"]["waiting"] is False
    assert client.get(f"/api/scans/{scan_id}/pages/1").status_code == 401
    ok = client.get(f"/api/scans/{scan_id}/pages/1", headers={"X-Scan-Token": token})
    assert ok.status_code == 200 and ok.content == b"\xff\xd8\xff one"
    assert ok.headers["content-type"].startswith("image/jpeg")


def test_scan_token_is_for_that_scan_only(world):
    client = world["client"]
    first = scan_one(client)
    second = scan_one(client)
    resp = client.get(f"/api/scans/{second['scan']['id']}",
                      headers={"X-Scan-Token": first["scan_token"]})
    assert resp.status_code == 401


def test_scan_token_expires_after_fifteen_minutes(world):
    client = world["client"]
    result = scan_one(client)
    world["clock"].advance(901)
    resp = client.get(f"/api/scans/{result['scan']['id']}",
                      headers={"X-Scan-Token": result["scan_token"]})
    assert resp.status_code == 401


def test_empty_feeder_gives_a_plain_message(world):
    world["printer"].feeder_loaded = False
    resp = world["client"].post("/api/scan", json={"source": "feeder", "duplex": "none"})
    assert resp.status_code == 503
    assert "feeder is empty" in resp.json()["error"]


def test_auto_source_uses_glass_when_feeder_is_empty(world):
    world["printer"].feeder_loaded = False
    scan_one(world["client"], source="auto")
    assert world["printer"].scan_calls[-1]["source"] == "glass"


def test_auto_source_uses_glass_when_feeder_state_is_not_reported(world):
    world["printer"].feeder_reports_state = False
    scan_one(world["client"], source="auto")
    assert world["printer"].scan_calls[-1]["source"] == "glass"


def test_manual_duplex_interleaves_fronts_and_reversed_backs(world):
    client, printer = world["client"], world["printer"]
    printer.next_pages = [[b"F0", b"F1"], [b"B0", b"B1"]]  # backs come off the flipped stack
    start = client.post("/api/scan", json={"source": "feeder", "duplex": "manual"}).json()
    assert start["stage"] == "front_done" and start["front_count"] == 2
    back = client.post(f"/api/scan/{start['draft_id']}/back").json()
    assert back["counts_match"] is True
    done = client.post(f"/api/scan/{start['draft_id']}/finish", json={"back_order": "reverse"}).json()
    assert done["warning"] is None
    scan_id = done["scan"]["id"]
    token = {"X-Scan-Token": done["scan_token"]}
    pages = [client.get(f"/api/scans/{scan_id}/pages/{n}", headers=token).content for n in range(1, 5)]
    assert pages == [b"F0", b"B1", b"F1", b"B0"]


def test_manual_duplex_same_order_keeps_scan_order(world):
    client, printer = world["client"], world["printer"]
    printer.next_pages = [[b"F0", b"F1"], [b"B0", b"B1"]]
    start = client.post("/api/scan", json={"source": "feeder", "duplex": "manual"}).json()
    client.post(f"/api/scan/{start['draft_id']}/back")
    done = client.post(f"/api/scan/{start['draft_id']}/finish", json={"back_order": "same"}).json()
    token = {"X-Scan-Token": done["scan_token"]}
    pages = [client.get(f"/api/scans/{done['scan']['id']}/pages/{n}", headers=token).content
             for n in range(1, 5)]
    assert pages == [b"F0", b"B0", b"F1", b"B1"]


def test_manual_duplex_warns_when_counts_differ(world):
    client, printer = world["client"], world["printer"]
    printer.next_pages = [[b"F0", b"F1", b"F2"], [b"B0"]]
    start = client.post("/api/scan", json={"source": "feeder", "duplex": "manual"}).json()
    back = client.post(f"/api/scan/{start['draft_id']}/back").json()
    assert back["counts_match"] is False
    done = client.post(f"/api/scan/{start['draft_id']}/finish", json={"back_order": "reverse"}).json()
    assert "Check the order" in done["warning"]


def test_manual_duplex_needs_the_feeder(world):
    resp = world["client"].post("/api/scan", json={"source": "glass", "duplex": "manual"})
    assert resp.status_code == 400


def test_native_duplex_is_refused_until_it_is_built(world):
    resp = world["client"].post("/api/scan", json={"source": "feeder", "duplex": "native"})
    assert resp.status_code == 400


def test_finish_without_backs_is_refused(world):
    client, printer = world["client"], world["printer"]
    start = client.post("/api/scan", json={"source": "feeder", "duplex": "manual"}).json()
    resp = client.post(f"/api/scan/{start['draft_id']}/finish", json={})
    assert resp.status_code == 400


def test_draft_expires_after_fifteen_minutes(world):
    client = world["client"]
    start = client.post("/api/scan", json={"source": "feeder", "duplex": "manual"}).json()
    world["clock"].advance(901)
    assert client.post(f"/api/scan/{start['draft_id']}/back").status_code == 404


# ---------------------------------------------------------------- Recent (PIN)

def test_recent_scans_need_the_pin(world):
    client = world["client"]
    scan_one(client)
    assert client.get("/api/scans").status_code == 401


def test_recent_list_with_pin_then_lock(world):
    client = world["client"]
    scan_one(client)
    headers = set_pin_and_unlock(client)
    assert len(client.get("/api/scans", headers=headers).json()["scans"]) == 1
    client.post("/api/pin/lock", headers=headers)
    assert client.get("/api/scans", headers=headers).status_code == 401


def test_wrong_pins_show_tries_left_then_lock(world):
    client = world["client"]
    client.post("/api/pin/set", json={"pin": "4821"})
    for expected in ["4 tries left", "3 tries left", "2 tries left", "1 tries left"]:
        resp = client.post("/api/pin/unlock", json={"pin": "0000"})
        assert resp.status_code == 400 and expected in resp.json()["error"]
    resp = client.post("/api/pin/unlock", json={"pin": "0000"})
    assert resp.status_code == 429
    assert resp.json()["retry_after"] == 300
    assert client.post("/api/pin/unlock", json={"pin": "4821"}).status_code == 429


def test_pin_must_be_four_digits(world):
    assert world["client"].post("/api/pin/set", json={"pin": "12345"}).status_code == 400


def test_delete_scan_needs_the_pin(world):
    client = world["client"]
    result = scan_one(client)
    assert client.delete(f"/api/scans/{result['scan']['id']}").status_code == 401
    headers = set_pin_and_unlock(client)
    assert client.delete(f"/api/scans/{result['scan']['id']}", headers=headers).status_code == 200


# ---------------------------------------------------------------- email

def test_email_sends_every_page_as_an_attachment(world):
    client, printer, mailer = world["client"], world["printer"], world["mailer"]
    printer.next_pages = [[b"F0", b"F1"], [b"B0", b"B1"]]
    start = client.post("/api/scan", json={"source": "feeder", "duplex": "manual", "name": "Invoice 12"}).json()
    client.post(f"/api/scan/{start['draft_id']}/back")
    done = client.post(f"/api/scan/{start['draft_id']}/finish", json={}).json()
    resp = client.post(f"/api/scans/{done['scan']['id']}/email",
                       json={"to": ["sam@example.com"]},
                       headers={"X-Scan-Token": done["scan_token"]})
    assert resp.status_code == 200
    sent = mailer.sent[0]
    assert sent["to"] == ["sam@example.com"]
    assert sent["subject"] == "Scan: Invoice 12"
    assert [a[0] for a in sent["attachments"]][0] == "Invoice-12-1.jpg"
    assert len(sent["attachments"]) == 4


def test_email_rejects_a_bad_address_and_sends_nothing(world):
    client, mailer = world["client"], world["mailer"]
    result = scan_one(client)
    resp = client.post(f"/api/scans/{result['scan']['id']}/email", json={"to": ["not an address"]},
                       headers={"X-Scan-Token": result["scan_token"]})
    assert resp.status_code == 400
    assert mailer.sent == []


def test_email_needs_access_to_the_scan(world):
    client = world["client"]
    result = scan_one(client)
    resp = client.post(f"/api/scans/{result['scan']['id']}/email", json={"to": ["a@example.com"]})
    assert resp.status_code == 401


# ---------------------------------------------------------------- the home server is down

def test_scans_wait_in_ram_when_the_server_is_down_and_are_saved_later(world):
    client, store = world["client"], world["store"]
    store.down = True
    result = scan_one(client)
    assert result["scan"]["waiting"] is True
    status = client.get("/api/status").json()
    assert status["server"] == {"reachable": False, "waiting_scans": 1}
    # The waiting scan is still previewable with its token.
    assert client.get(f"/api/scans/{result['scan']['id']}/pages/1",
                      headers={"X-Scan-Token": result["scan_token"]}).status_code == 200
    store.down = False
    status = client.get("/api/status").json()
    assert status["server"] == {"reachable": True, "waiting_scans": 0}
    assert len(store.list_scans()) == 1


def test_printing_keeps_working_when_the_server_is_down(world):
    client, store = world["client"], world["store"]
    store.down = True
    link = client.post("/api/print/qr", json={}).json()
    token = link["url"].rsplit("/", 1)[1]
    resp = client.post(f"/api/upload/{token}", files={"file": ("a.pdf", PDF, "application/pdf")})
    assert resp.status_code == 200
    assert len(world["printer"].prints) == 1


def test_settings_show_the_cache_when_the_server_is_down(world):
    client, store = world["client"], world["store"]
    assert client.get("/api/settings").json()["cached"] is False
    store.down = True
    cached = client.get("/api/settings").json()
    assert cached["cached"] is True and cached["retention_hours"] == 48


def test_settings_are_unavailable_with_no_cache_and_server_down(world):
    world["store"].down = True
    assert world["client"].get("/api/settings").status_code == 503


# ---------------------------------------------------------------- phone print

def _link(client, **options):
    link = client.post("/api/print/qr", json=options).json()
    assert "<svg" in link["qr_svg"]
    return link["url"].rsplit("/", 1)[1]


def test_phone_upload_prints_once_then_the_link_is_dead(world):
    client, printer = world["client"], world["printer"]
    token = _link(client, copies=2, duplex="long", colour="gray", name="Contract")
    page = client.get(f"/upload/{token}")
    assert page.status_code == 200 and "<form" in page.text
    ok = client.post(f"/api/upload/{token}", files={"file": ("c.pdf", PDF, "application/pdf")})
    assert ok.status_code == 200 and "Sent to the printer" in ok.text
    data, mime, options = printer.prints[0]
    assert data == PDF and mime == "application/pdf"
    assert options == {"name": "Contract", "copies": 2, "duplex": "long", "colour": "gray"}
    again = client.post(f"/api/upload/{token}", files={"file": ("c.pdf", PDF, "application/pdf")})
    assert again.status_code == 400 and "already used" in again.json()["error"]


def test_a_wrong_file_type_does_not_use_up_the_link(world):
    client = world["client"]
    token = _link(client)
    bad = client.post(f"/api/upload/{token}",
                      files={"file": ("virus.exe", b"MZ\x90\x00", "application/octet-stream")})
    assert bad.status_code == 400
    good = client.post(f"/api/upload/{token}", files={"file": ("ok.png", b"\x89PNG\r\n\x1a\nxx", "image/png")})
    assert good.status_code == 200


def test_file_type_is_read_from_the_bytes_not_the_name(world):
    client = world["client"]
    token = _link(client)
    resp = client.post(f"/api/upload/{token}",
                       files={"file": ("photo.pdf", b"<html>not a pdf</html>", "application/pdf")})
    assert resp.status_code == 400


def test_upload_size_limit(world):
    client = world["client"]
    token = _link(client)
    big = b"%PDF-" + b"0" * (1024 * 1024)
    resp = client.post(f"/api/upload/{token}", files={"file": ("big.pdf", big, "application/pdf")})
    assert resp.status_code == 413


def test_expired_upload_link(world):
    client = world["client"]
    token = _link(client)
    world["clock"].advance(301)
    assert client.get(f"/upload/{token}").status_code == 200  # the page itself is still shown
    resp = client.post(f"/api/upload/{token}", files={"file": ("a.pdf", PDF, "application/pdf")})
    assert resp.status_code == 400 and "expired" in resp.json()["error"]


def test_bad_token_shapes_are_rejected(world):
    assert world["client"].get("/upload/<script>").status_code == 404


def test_print_options_are_limited(world):
    client = world["client"]
    assert client.post("/api/print/qr", json={"copies": 500}).status_code == 422
    assert client.post("/api/print/qr", json={"duplex": "both"}).status_code == 422


def test_print_queue_and_cancel(world):
    client = world["client"]
    token = _link(client, name="Report")
    client.post(f"/api/upload/{token}", files={"file": ("r.pdf", PDF, "application/pdf")})
    jobs = client.get("/api/print/queue").json()["jobs"]
    assert jobs[0]["name"] == "Report"
    assert client.delete(f"/api/print/queue/{jobs[0]['id']}").status_code == 200
    assert client.delete(f"/api/print/queue/{jobs[0]['id']}").status_code == 404


# ---------------------------------------------------------------- favourites and settings

def test_favourites_add_list_remove(world):
    client = world["client"]
    fav = client.post("/api/favourites", json={"name": "Sam", "email": "sam@example.com"}).json()
    assert client.post("/api/favourites", json={"name": "Sam", "email": "SAM@example.com"}).status_code == 400
    assert client.post("/api/favourites", json={"name": "X", "email": "nope"}).status_code == 400
    assert [f["email"] for f in client.get("/api/favourites").json()["favourites"]] == ["sam@example.com"]
    assert client.delete(f"/api/favourites/{fav['id']}").status_code == 200
    assert client.delete(f"/api/favourites/{fav['id']}").status_code == 404


def test_settings_change_needs_the_pin_and_are_checked(world):
    client = world["client"]
    assert client.put("/api/settings", json={"retention_hours": 72}).status_code == 401
    headers = set_pin_and_unlock(client)
    assert client.put("/api/settings", json={"retention_hours": 12}, headers=headers).status_code == 400
    resp = client.put("/api/settings", json={"retention_hours": 72}, headers=headers)
    assert resp.status_code == 200 and resp.json()["retention_hours"] == 72


def test_activity_is_recorded(world):
    client = world["client"]
    scan_one(client)
    texts = [a["text"] for a in client.get("/api/activity").json()["activity"]]
    assert any(t.startswith("Scanned 1 page") for t in texts)
