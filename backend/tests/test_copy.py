import pytest
from fastapi.testclient import TestClient

from printos.app import create_app
from printos.config import Settings
from printos.pdf import pages_to_pdf
from printos.store import MemoryStore

from .fakes import RecordingMailer, ScriptedPrinter


def jpeg(colour="RGB"):
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new(colour, (120, 160), "white").save(out, format="JPEG")
    return out.getvalue()


@pytest.fixture
def world(clock):
    printer = ScriptedPrinter()
    app = create_app(Settings(), store=MemoryStore(clock), printer=printer,
                     mailer=RecordingMailer(), clock=clock)
    return {"client": TestClient(app), "printer": printer}


def test_pages_become_one_pdf():
    pdf = pages_to_pdf([jpeg(), jpeg("L")])
    assert pdf.startswith(b"%PDF")
    assert pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") >= 2 or b"/Count 2" in pdf


def test_pdf_needs_at_least_one_page():
    from printos.errors import BadRequest

    with pytest.raises(BadRequest):
        pages_to_pdf([])


def test_copy_scans_then_prints_copies_of_one_pdf(world):
    printer = world["printer"]
    printer.next_pages = [[jpeg(), jpeg()]]
    resp = world["client"].post("/api/copy", json={"copies": 3, "colour": "gray", "source": "glass"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"job_id": "PrintOS-1", "pages": 2, "copies": 3}
    data, mime, options = printer.prints[0]
    assert mime == "application/pdf" and data.startswith(b"%PDF")
    assert options["copies"] == 3 and options["colour"] == "gray"


def test_copy_with_empty_feeder_says_so(world):
    world["printer"].feeder_loaded = False
    resp = world["client"].post("/api/copy", json={"source": "feeder"})
    assert resp.status_code == 503
    assert world["printer"].prints == []


def test_copy_does_not_keep_the_scan(world):
    world["printer"].next_pages = [[jpeg()]]
    world["client"].post("/api/copy", json={"source": "glass"})
    assert world["client"].get("/api/status").json()["server"]["waiting_scans"] == 0
