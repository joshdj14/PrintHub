import pytest
from fastapi.testclient import TestClient

from printos.app import create_app
from printos.config import Settings
from printos.share import ShareLinks
from printos.store import MemoryStore

from .fakes import RecordingMailer, ScriptedPrinter


@pytest.fixture
def world(clock):
    printer = ScriptedPrinter()
    printer.next_pages = [[b"\xff\xd8\xff page-one", b"\xff\xd8\xff page-two"]]
    store = MemoryStore(clock)
    mailer = RecordingMailer()
    app = create_app(Settings(), store=store, printer=printer, mailer=mailer, clock=clock,
                     network_name=lambda: None)
    client = TestClient(app)
    start = client.post("/api/scan", json={"source": "glass", "duplex": "none"}).json()
    return {"client": client, "clock": clock, "scan": start["scan"], "token": start["scan_token"],
            "mailer": mailer}


def make_link(world):
    resp = world["client"].post(f"/api/scans/{world['scan']['id']}/phone-link",
                                headers={"X-Scan-Token": world["token"]})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_phone_link_needs_access_to_the_scan(world):
    resp = world["client"].post(f"/api/scans/{world['scan']['id']}/phone-link")
    assert resp.status_code == 401


def test_phone_link_has_url_and_qr(world):
    link = make_link(world)
    assert "/share/" in link["url"]
    assert "<svg" in link["qr_svg"]


def test_phone_download_gives_each_page_as_an_attachment(world):
    client = world["client"]
    token = make_link(world)["url"].rsplit("/", 1)[1]
    page = client.get(f"/share/{token}/1")
    assert page.status_code == 200
    assert page.content.endswith(b"page-one")
    assert "attachment" in page.headers["content-disposition"]
    assert "no-store" in page.headers["cache-control"]


def test_link_retires_after_every_page_is_fetched(world):
    client = world["client"]
    token = make_link(world)["url"].rsplit("/", 1)[1]
    client.get(f"/share/{token}/1")
    client.get(f"/share/{token}/2")
    assert client.get(f"/share/{token}/1").status_code == 404


def test_link_expires_after_five_minutes(world):
    client = world["client"]
    token = make_link(world)["url"].rsplit("/", 1)[1]
    world["clock"].advance(301)
    assert client.get(f"/share/{token}/1").status_code == 404
    assert client.get(f"/share/{token}").status_code == 404


def test_share_page_lists_pages(world):
    client = world["client"]
    token = make_link(world)["url"].rsplit("/", 1)[1]
    page = client.get(f"/share/{token}")
    assert page.status_code == 200
    assert f"/share/{token}/1" in page.text and f"/share/{token}/2" in page.text


def test_bad_share_token_is_refused(world):
    assert world["client"].get("/share/<script>/1").status_code == 404


def test_share_links_unit(clock):
    links = ShareLinks(clock, ttl_seconds=60)
    link = links.create("scan-1", page_count=2)
    links.mark_page(link["token"], 1)
    assert links.get(link["token"])["pages"] == {1}
    links.mark_page(link["token"], 2)
    from printos.errors import NotFound

    with pytest.raises(NotFound):
        links.get(link["token"])


def test_status_says_whether_email_is_set_up(world):
    status = world["client"].get("/api/status").json()
    assert status["email"] == {"configured": True}
