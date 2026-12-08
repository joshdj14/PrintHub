import io
import struct
import subprocess

import httpx
import pytest
from PIL import Image

from printos.errors import PrinterUnavailable
from printos.printer.escl import EsclClient, parse_capabilities, parse_status
from printos.printer.ipp import IppClient, decode_response, encode_request, _attr, _text
from printos.printer.ippusb import IppUsbPrinter
from printos.printer.simulated import SimulatedPrinter


# ---------------------------------------------------------------- simulated printer

def test_simulated_reports_single_sided_feeder_by_default():
    caps = SimulatedPrinter().capabilities()
    assert "adf_duplex" not in caps["scanner"]
    assert caps["scanner"]["glass"] and caps["scanner"]["feeder"]


def test_simulated_can_report_adf_duplex():
    caps = SimulatedPrinter(adf_duplex=True).capabilities()
    assert caps["scanner"]["adf_duplex"] is True


def test_empty_feeder_is_an_error_not_a_sheet_count():
    printer = SimulatedPrinter(feeder_loaded=False)
    assert printer.status()["feeder_loaded"] is False
    with pytest.raises(PrinterUnavailable):
        printer.scan(source="feeder", colour="color", dpi=300)
    assert len(printer.scan(source="glass", colour="color", dpi=300)) == 1


def test_scan_returns_real_jpegs():
    pages = SimulatedPrinter(feeder_pages=3).scan(source="feeder", colour="gray", dpi=150)
    assert len(pages) == 3
    image = Image.open(io.BytesIO(pages[0]))
    assert image.format == "JPEG"
    assert image.mode == "L"


def test_asleep_printer_refuses_work_and_says_so():
    printer = SimulatedPrinter(asleep=True)
    assert printer.status()["state"] == "sleeping"
    with pytest.raises(PrinterUnavailable):
        printer.print_file(b"%PDF", "application/pdf", {})


def test_print_queue_and_cancel():
    printer = SimulatedPrinter()
    job = printer.print_file(b"%PDF-1.4", "application/pdf", {"name": "Report"})
    assert printer.queue()[0]["name"] == "Report"
    assert printer.cancel(job)
    assert printer.queue() == []
    assert not printer.cancel(job)


def test_supplies_lists_every_level_reported():
    names = [s["name"] for s in SimulatedPrinter().supplies()]
    assert names == ["Black", "Cyan", "Magenta", "Yellow"]


# ---------------------------------------------------------------- IPP encoding and decoding

def _ipp_response(status: int, groups: list[tuple[int, list[bytes]]]) -> bytes:
    body = struct.pack(">BBHi", 2, 0, status, 1)
    for tag, attrs in groups:
        body += bytes([tag]) + b"".join(attrs)
    return body + bytes([0x03])


def test_request_has_version_operation_and_uri():
    body = encode_request(0x000B, 7, "ipp://localhost/ipp/print", [_text(0x44, "requested-attributes", ["printer-state"])])
    assert body[:2] == bytes([2, 0])
    assert struct.unpack(">H", body[2:4])[0] == 0x000B
    assert struct.unpack(">i", body[4:8])[0] == 7
    assert b"ipp://localhost/ipp/print" in body
    assert body.endswith(bytes([0x03]))


def test_decodes_printer_attributes_and_additional_values():
    attrs = [
        _attr(0x23, "printer-state", struct.pack(">i", 3)),
        _attr(0x44, "printer-state-reasons", b"none"),
        _attr(0x41, "printer-make-and-model", b"HP Smart Tank 7600"),
        _attr(0x22, "color-supported", b"\x01"),
        _attr(0x44, "marker-names", b"Black"),
        _attr(0x44, "", b"Cyan"),
        _attr(0x21, "marker-levels", struct.pack(">i", 72)),
        _attr(0x21, "", struct.pack(">i", -2)),
    ]
    parsed = decode_response(_ipp_response(0, [(0x04, attrs)]))
    printer = parsed.printer()
    assert parsed.status_code == 0
    assert printer["printer-state"] == [3]
    assert printer["printer-state-reasons"] == ["none"]
    assert printer["printer-make-and-model"] == ["HP Smart Tank 7600"]
    assert printer["color-supported"] == [True]
    assert printer["marker-names"] == ["Black", "Cyan"]
    assert printer["marker-levels"] == [72, -2]


def test_ipp_client_maps_an_error_status_to_printer_unavailable():
    def handler(request):
        return httpx.Response(200, content=_ipp_response(0x0500, []))

    client = IppClient("http://localhost:60000/ipp/print", transport=httpx.MockTransport(handler))
    with pytest.raises(PrinterUnavailable):
        client.get_printer_attributes(["printer-state"])


def test_ipp_client_maps_unreachable_to_printer_unavailable():
    def handler(request):
        raise httpx.ConnectError("refused")

    client = IppClient("http://localhost:60000/ipp/print", transport=httpx.MockTransport(handler))
    with pytest.raises(PrinterUnavailable):
        client.get_printer_attributes(["printer-state"])


# ---------------------------------------------------------------- eSCL parsing

CAPS_XML = b"""<?xml version="1.0"?>
<scan:ScannerCapabilities xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03"
  xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">
  <pwg:Version>2.0</pwg:Version>
  <pwg:MakeAndModel>HP Smart Tank 7600</pwg:MakeAndModel>
  <scan:Platen><scan:PlatenInputCaps>
    <scan:SettingProfiles><scan:SettingProfile><scan:ColorModes>
      <scan:ColorMode>RGB24</scan:ColorMode><scan:ColorMode>Grayscale8</scan:ColorMode>
    </scan:ColorModes>
    <scan:DocumentFormats><pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat></scan:DocumentFormats>
    <scan:SupportedResolutions><scan:DiscreteResolutions>
      <scan:DiscreteResolution><scan:XResolution>300</scan:XResolution><scan:YResolution>300</scan:YResolution></scan:DiscreteResolution>
      <scan:DiscreteResolution><scan:XResolution>600</scan:XResolution><scan:YResolution>600</scan:YResolution></scan:DiscreteResolution>
    </scan:DiscreteResolutions></scan:SupportedResolutions>
    </scan:SettingProfile></scan:SettingProfiles>
  </scan:PlatenInputCaps></scan:Platen>
  <scan:Adf><scan:AdfSimplexInputCaps><scan:SettingProfiles><scan:SettingProfile>
    <scan:ColorModes><scan:ColorMode>RGB24</scan:ColorMode></scan:ColorModes>
  </scan:SettingProfile></scan:SettingProfiles></scan:AdfSimplexInputCaps></scan:Adf>
</scan:ScannerCapabilities>"""

STATUS_XML = b"""<?xml version="1.0"?>
<scan:ScannerStatus xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03"
  xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">
  <pwg:Version>2.0</pwg:Version><pwg:State>Idle</pwg:State>
  <scan:Adf><scan:AdfState>ScannerAdfEmpty</scan:AdfState></scan:Adf>
</scan:ScannerStatus>"""


def test_parses_capabilities_and_never_invents_adf_duplex():
    caps = parse_capabilities(CAPS_XML)
    assert caps["glass"] is True and caps["feeder"] is True
    assert "adf_duplex" not in caps
    assert caps["resolutions"] == [300, 600]
    assert caps["colour_modes"] == ["RGB24", "Grayscale8"]


def test_parses_adf_duplex_when_reported():
    xml = CAPS_XML.replace(b"</scan:ScannerCapabilities>",
                           b"<scan:AdfDuplexInputCaps/></scan:ScannerCapabilities>")
    assert parse_capabilities(xml)["adf_duplex"] is True


def test_feeder_status_is_loaded_or_empty_only():
    assert parse_status(STATUS_XML)["feeder_loaded"] is False
    loaded = STATUS_XML.replace(b"ScannerAdfEmpty", b"ScannerAdfLoaded")
    assert parse_status(loaded)["feeder_loaded"] is True


def _escl_handler(pages: list[bytes], feeder_loaded: bool = True, deleted: list | None = None):
    state = {"next": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/ScannerCapabilities"):
            return httpx.Response(200, content=CAPS_XML)
        if request.method == "GET" and path.endswith("/ScannerStatus"):
            xml = STATUS_XML if not feeder_loaded else STATUS_XML.replace(b"ScannerAdfEmpty", b"ScannerAdfLoaded")
            return httpx.Response(200, content=xml)
        if request.method == "POST" and path.endswith("/ScanJobs"):
            assert b"<pwg:InputSource>Feeder</pwg:InputSource>" in request.content
            return httpx.Response(201, headers={"Location": "/eSCL/ScanJobs/42"})
        if request.method == "GET" and path.endswith("/NextDocument"):
            if state["next"] < len(pages):
                page = pages[state["next"]]
                state["next"] += 1
                return httpx.Response(200, content=page)
            return httpx.Response(404)
        if request.method == "DELETE":
            if deleted is not None:
                deleted.append(path)
            return httpx.Response(200)
        return httpx.Response(500)

    return handler


def test_scan_fetches_every_page_then_deletes_the_job():
    deleted = []
    client = EsclClient("http://localhost:60000/eSCL",
                        transport=httpx.MockTransport(_escl_handler([b"p1", b"p2"], deleted=deleted)),
                        sleep=lambda s: None)
    assert client.scan("feeder", "color", 300) == [b"p1", b"p2"]
    assert deleted == ["/eSCL/ScanJobs/42"]


def test_empty_feeder_is_refused_before_a_job_starts():
    client = EsclClient("http://localhost:60000/eSCL",
                        transport=httpx.MockTransport(_escl_handler([], feeder_loaded=False)))
    with pytest.raises(PrinterUnavailable, match="feeder is empty"):
        client.scan("feeder", "color", 300)


def test_busy_scanner_is_retried_then_gives_up():
    waits = []

    def handler(request):
        if request.url.path.endswith("/ScannerStatus"):
            return httpx.Response(200, content=STATUS_XML.replace(b"ScannerAdfEmpty", b"ScannerAdfLoaded"))
        if request.method == "POST":
            return httpx.Response(201, headers={"Location": "/eSCL/ScanJobs/9"})
        return httpx.Response(503)

    client = EsclClient("http://localhost:60000/eSCL", transport=httpx.MockTransport(handler),
                        sleep=waits.append)
    with pytest.raises(PrinterUnavailable, match="busy"):
        client.scan("feeder", "color", 300)
    assert len(waits) == 10


def test_scan_waits_out_a_busy_scanner_and_then_scans():
    waits = []
    busy_answers = [2]  # the scanner refuses twice, then accepts
    pages_sent = [0]

    def handler(request):
        if request.url.path.endswith("/ScannerStatus"):
            return httpx.Response(200, content=STATUS_XML.replace(b"ScannerAdfEmpty", b"ScannerAdfLoaded"))
        if request.method == "POST":
            if busy_answers[0] > 0:
                busy_answers[0] -= 1
                return httpx.Response(503)
            return httpx.Response(201, headers={"Location": "/eSCL/ScanJobs/9"})
        if request.method == "DELETE":
            return httpx.Response(200)
        if request.url.path.endswith("/NextDocument"):
            if pages_sent[0] == 0:
                pages_sent[0] += 1
                return httpx.Response(200, content=b"page")
            return httpx.Response(404)
        return httpx.Response(500)

    client = EsclClient("http://localhost:60000/eSCL", transport=httpx.MockTransport(handler),
                        sleep=waits.append)
    assert client.scan("glass", "color", 300) == [b"page"]
    assert waits == [2.0, 2.0]


def test_scan_settings_use_standard_escl_names():
    body = EsclClient._settings_xml("glass", "bw", 600).decode()
    assert "<pwg:InputSource>Platen</pwg:InputSource>" in body
    assert "<scan:ColorMode>BlackAndWhite1</scan:ColorMode>" in body
    assert "<scan:XResolution>600</scan:XResolution>" in body


# ---------------------------------------------------------------- ipp-usb adapter

def _ipp_attrs_handler():
    attrs = [
        _attr(0x23, "printer-state", struct.pack(">i", 3)),
        _attr(0x44, "printer-state-reasons", b"none"),
        _attr(0x41, "printer-make-and-model", b"HP Smart Tank 7600"),
        _attr(0x44, "sides-supported", b"one-sided"),
        _attr(0x44, "", b"two-sided-long-edge"),
        _attr(0x44, "marker-names", b"Black"),
        _attr(0x44, "", b"Cyan"),
        _attr(0x44, "", b"Magenta"),
        _attr(0x42, "marker-colors", b"#000000"),
        _attr(0x21, "marker-levels", struct.pack(">i", 72)),
        _attr(0x21, "", struct.pack(">i", -2)),
        _attr(0x21, "", struct.pack(">i", 40)),
        _attr(0x21, "marker-high-levels", struct.pack(">i", 100)),
    ]

    def handler(request):
        return httpx.Response(200, content=_ipp_response(0, [(0x04, attrs)]))

    return handler


def _fake_run(stdout="request id is PrintOS-42 (1 file(s))\n", returncode=0, calls=None):
    def run(args, **kwargs):
        if calls is not None:
            calls.append(args)
        return subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr="")

    return run


def test_supplies_report_only_real_levels(tmp_path):
    printer = IppUsbPrinter("http://x/eSCL", "http://x/ipp", "PrintOS", run=_fake_run(),
                            scratch_dir=str(tmp_path),
                            ipp=IppClient("http://x/ipp", transport=httpx.MockTransport(_ipp_attrs_handler())))
    supplies = printer.supplies()
    assert supplies == [{"name": "Black", "colour": "#000000", "level": 72},
                        {"name": "Magenta", "colour": None, "level": 40}]


def test_status_reads_ipp_and_maps_state(tmp_path):
    from printos.printer.escl import EsclClient as E

    escl = E("http://x/eSCL", transport=httpx.MockTransport(_escl_handler([])))
    printer = IppUsbPrinter("http://x/eSCL", "http://x/ipp", "PrintOS", run=_fake_run(),
                            scratch_dir=str(tmp_path), escl=escl,
                            ipp=IppClient("http://x/ipp", transport=httpx.MockTransport(_ipp_attrs_handler())))
    status = printer.status()
    assert status["state"] == "ready"
    assert status["model"] == "HP Smart Tank 7600"
    assert status["reasons"] == []
    assert status["feeder_loaded"] is True


def test_status_is_offline_when_ipp_is_down(tmp_path):
    def down(request):
        raise httpx.ConnectError("refused")

    printer = IppUsbPrinter("http://x/eSCL", "http://x/ipp", "PrintOS", run=_fake_run(),
                            scratch_dir=str(tmp_path),
                            ipp=IppClient("http://x/ipp", transport=httpx.MockTransport(down)))
    status = printer.status()
    assert status["state"] == "offline"
    assert status["model"] is None


def test_print_hands_the_file_to_cups_and_deletes_the_copy(tmp_path):
    calls = []
    printer = IppUsbPrinter("http://x/eSCL", "http://x/ipp", "PrintOS", run=_fake_run(calls=calls),
                            scratch_dir=str(tmp_path))
    job = printer.print_file(b"%PDF-1.4 test", "application/pdf",
                             {"name": "Invoice", "copies": 2, "duplex": "long", "colour": "gray"})
    assert job == "PrintOS-42"
    args = calls[0]
    assert args[:4] == ["lp", "-d", "PrintOS", "-t"]
    assert "-n" in args and "2" in args
    assert "sides=two-sided-long-edge" in args
    assert "print-color-mode=monochrome" in args
    assert args[-1].endswith(".pdf")
    assert list(tmp_path.iterdir()) == []  # the copy is gone


def test_print_refuses_unknown_types_and_bad_copies(tmp_path):
    printer = IppUsbPrinter("http://x/eSCL", "http://x/ipp", "PrintOS", run=_fake_run(),
                            scratch_dir=str(tmp_path))
    with pytest.raises(PrinterUnavailable):
        printer.print_file(b"MZ", "application/x-msdownload", {})
    with pytest.raises(PrinterUnavailable):
        printer.print_file(b"%PDF", "application/pdf", {"copies": 500})


def test_cancel_rejects_odd_job_ids(tmp_path):
    calls = []
    printer = IppUsbPrinter("http://x/eSCL", "http://x/ipp", "PrintOS", run=_fake_run(calls=calls),
                            scratch_dir=str(tmp_path))
    assert printer.cancel("PrintOS-42")
    assert not printer.cancel("1; rm -rf /")
    assert calls == [["cancel", "PrintOS-42"]]


def test_scan_gives_up_when_the_scanner_stays_busy_to_start():
    waits = []

    def handler(request):
        if request.url.path.endswith("/ScannerStatus"):
            return httpx.Response(200, content=STATUS_XML.replace(b"ScannerAdfEmpty", b"ScannerAdfLoaded"))
        if request.method == "POST":
            return httpx.Response(503)
        return httpx.Response(500)

    client = EsclClient("http://localhost:60000/eSCL", transport=httpx.MockTransport(handler),
                        sleep=waits.append)
    with pytest.raises(PrinterUnavailable, match="busy"):
        client.scan("glass", "color", 300)
    assert len(waits) == 8
