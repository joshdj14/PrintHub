"""eSCL (AirScan) client for the scanner, through ipp-usb on localhost.

What it reads: ScannerCapabilities (glass, feeder, AdfDuplex, resolutions, colour modes) and
ScannerStatus (feeder loaded or empty; never a sheet count). What it does: start a job, then
fetch pages with NextDocument until the printer has no more.

Only the XML element names from the eSCL spec are used, ignoring namespaces, so small
differences between printers do not break parsing. The XML fixtures in tests/ are written
from the spec, not from a real printer: check them on the 7600 before relying on them.
"""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from typing import Any, Callable

import httpx

from ..errors import PrinterUnavailable

COLOUR_TO_ESCL = {"color": "RGB24", "gray": "Grayscale8", "bw": "BlackAndWhite1"}
MAX_PAGES = 200  # a safety limit, far above what the feeder holds


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_all(root: ET.Element, name: str) -> list[ET.Element]:
    return [el for el in root.iter() if _local(el.tag) == name]


def _texts(root: ET.Element, name: str) -> list[str]:
    return [(el.text or "").strip() for el in _find_all(root, name) if (el.text or "").strip()]


def parse_capabilities(xml: bytes) -> dict[str, Any]:
    root = ET.fromstring(xml)
    scanner: dict[str, Any] = {}
    if _find_all(root, "Platen"):
        scanner["glass"] = True
    if _find_all(root, "Adf") or _find_all(root, "AdfSimplexInputCaps"):
        scanner["feeder"] = True
    if _find_all(root, "AdfDuplexInputCaps"):
        scanner["adf_duplex"] = True
    resolutions = sorted({int(v) for v in _texts(root, "XResolution") if v.isdigit()})
    if resolutions:
        scanner["resolutions"] = resolutions
    modes = [v for v in _texts(root, "ColorMode") if v in COLOUR_TO_ESCL.values()]
    if modes:
        scanner["colour_modes"] = _unique(modes)
    return scanner


def _unique(values: list[str]) -> list[str]:
    seen: list[str] = []
    for v in values:
        if v not in seen:
            seen.append(v)
    return seen


def parse_status(xml: bytes) -> dict[str, Any]:
    root = ET.fromstring(xml)
    state = (_texts(root, "State") or [""])[0].lower()
    adf_state = (_texts(root, "AdfState") or [None])[0]
    result: dict[str, Any] = {"state": state or None}
    if adf_state is not None:
        result["feeder_loaded"] = adf_state == "ScannerAdfLoaded"
    return result


START_ATTEMPTS = 8
START_WAIT_SECONDS = 2.0


class EsclClient:
    def __init__(self, base_url: str, timeout: float = 30.0, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.base = base_url.rstrip("/")
        self._client = httpx.Client(timeout=timeout, transport=transport)
        self._sleep = sleep

    def _get(self, url: str) -> httpx.Response:
        try:
            resp = self._client.get(url)
        except httpx.HTTPError as err:
            raise PrinterUnavailable("The scanner is not answering over USB.") from err
        return resp

    def capabilities(self) -> dict[str, Any]:
        resp = self._get(f"{self.base}/ScannerCapabilities")
        if resp.status_code != 200:
            raise PrinterUnavailable("The scanner did not report its capabilities.")
        return parse_capabilities(resp.content)

    def status(self) -> dict[str, Any]:
        resp = self._get(f"{self.base}/ScannerStatus")
        if resp.status_code != 200:
            raise PrinterUnavailable("The scanner did not report its status.")
        return parse_status(resp.content)

    @staticmethod
    def _settings_xml(source: str, colour: str, dpi: int) -> bytes:
        input_source = "Feeder" if source == "feeder" else "Platen"
        # Full page at the requested resolution. The printer clips to its own limits.
        width = int(8.27 * dpi)
        height = int(11.69 * dpi)
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<scan:ScanSettings xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" '
            'xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">'
            '<pwg:Version>2.0</pwg:Version><scan:Intent>Document</scan:Intent>'
            '<pwg:ScanRegions><pwg:ScanRegion>'
            f'<pwg:Width>{width}</pwg:Width><pwg:Height>{height}</pwg:Height>'
            '<pwg:XOffset>0</pwg:XOffset><pwg:YOffset>0</pwg:YOffset>'
            '</pwg:ScanRegion></pwg:ScanRegions>'
            f'<pwg:InputSource>{input_source}</pwg:InputSource>'
            f'<scan:ColorMode>{COLOUR_TO_ESCL[colour]}</scan:ColorMode>'
            f'<scan:XResolution>{dpi}</scan:XResolution><scan:YResolution>{dpi}</scan:YResolution>'
            '<pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat>'
            '</scan:ScanSettings>'
        ).encode("utf-8")

    def scan(self, source: str, colour: str, dpi: int) -> list[bytes]:
        if colour not in COLOUR_TO_ESCL:
            raise ValueError(f"unknown colour mode: {colour}")
        if source == "feeder" and not self.status().get("feeder_loaded"):
            raise PrinterUnavailable("The feeder is empty. Load paper and try again.")
        resp = self._start_job(source, colour, dpi)
        job_url = resp.headers.get("Location")
        if not job_url:
            raise PrinterUnavailable("The scanner did not return a job address.")
        if job_url.startswith("/"):
            job_url = self.base.split("/eSCL")[0] + job_url
        pages: list[bytes] = []
        try:
            for _ in range(MAX_PAGES):
                page = self._next_document(job_url)
                if page is None:
                    break
                pages.append(page)
        finally:
            try:
                self._client.delete(job_url)
            except httpx.HTTPError:
                pass
        if not pages:
            raise PrinterUnavailable("The scanner returned no pages.")
        return pages

    def _start_job(self, source: str, colour: str, dpi: int) -> httpx.Response:
        # A 503 here means the scanner is still finishing the previous job. Nothing has
        # started, so it is safe to ask again after a short wait.
        for _attempt in range(START_ATTEMPTS):
            try:
                resp = self._client.post(f"{self.base}/ScanJobs",
                                         content=self._settings_xml(source, colour, dpi),
                                         headers={"Content-Type": "text/xml"})
            except httpx.HTTPError as err:
                raise PrinterUnavailable("The scanner is not answering over USB.") from err
            if resp.status_code == 201:
                return resp
            if resp.status_code != 503:
                raise PrinterUnavailable("The scanner refused the scan (HTTP %d)." % resp.status_code)
            self._sleep(START_WAIT_SECONDS)
        raise PrinterUnavailable("The scanner is busy. Try again in a moment.")

    def _next_document(self, job_url: str) -> bytes | None:
        for _attempt in range(10):
            resp = self._get(f"{job_url}/NextDocument")
            if resp.status_code == 200:
                return resp.content
            if resp.status_code in (404, 410):
                return None  # no more pages
            if resp.status_code == 503:  # busy: wait and ask again
                self._sleep(1.0)
                continue
            raise PrinterUnavailable("The scanner stopped during the scan (HTTP %d)."
                                     % resp.status_code)
        raise PrinterUnavailable("The scanner stayed busy. Try again.")
