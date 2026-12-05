"""The real printer, through ipp-usb (IPP printing and eSCL scanning on localhost) and CUPS.

Print jobs are written to a file in /dev/shm (RAM), handed to CUPS with `lp`, and deleted as
soon as `lp` returns. Nothing is written to the SD card.

Nothing here has been run against a real printer yet. The unit tests use recorded responses.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from typing import Any, Callable

from ..errors import PrinterUnavailable
from .escl import EsclClient
from .ipp import IppClient

PRINTER_STATE = {3: "ready", 4: "busy", 5: "offline"}
COLOUR_MODE = {"color": None, "gray": "monochrome", "bw": "monochrome"}
ATTRIBUTES = [
    "printer-state", "printer-state-reasons", "printer-make-and-model", "color-supported",
    "sides-supported", "media-supported", "marker-names", "marker-colors", "marker-levels",
    "marker-high-levels",
]
Runner = Callable[..., subprocess.CompletedProcess]


class IppUsbPrinter:
    def __init__(self, escl_url: str, ipp_url: str, cups_queue: str,
                 run: Runner = subprocess.run, scratch_dir: str | None = None,
                 escl: EsclClient | None = None, ipp: IppClient | None = None):
        self.queue_name = cups_queue
        self._run = run
        self._scratch = scratch_dir or ("/dev/shm" if os.path.isdir("/dev/shm") else None)
        self._escl = escl or EsclClient(escl_url)
        self._ipp = ipp or IppClient(ipp_url)

    # --- status and capabilities

    def _printer_attributes(self) -> dict[str, list[Any]]:
        return self._ipp.get_printer_attributes(ATTRIBUTES)

    def status(self) -> dict[str, Any]:
        try:
            attrs = self._printer_attributes()
        except PrinterUnavailable:
            return {"model": None, "state": "offline", "feeder_loaded": None,
                    "reasons": ["The printer is not answering over USB."]}
        state_code = (attrs.get("printer-state") or [None])[0]
        result: dict[str, Any] = {
            "model": (attrs.get("printer-make-and-model") or [None])[0],
            "state": PRINTER_STATE.get(state_code),
            "reasons": [r for r in attrs.get("printer-state-reasons", []) if r != "none"],
            "feeder_loaded": None,
        }
        try:
            result["feeder_loaded"] = self._escl.status().get("feeder_loaded")
        except PrinterUnavailable:
            pass  # scanner status is optional: the printer may not expose eSCL
        return result

    def capabilities(self) -> dict[str, Any]:
        caps: dict[str, Any] = {"scanner": None, "printer": None}
        try:
            caps["scanner"] = self._escl.capabilities()
        except PrinterUnavailable:
            pass
        try:
            attrs = self._printer_attributes()
        except PrinterUnavailable:
            return caps
        printer: dict[str, Any] = {}
        if "color-supported" in attrs:
            printer["colour"] = bool(attrs["color-supported"][0])
        sides = attrs.get("sides-supported", [])
        if sides:
            printer["duplex"] = "two-sided-long-edge" in sides
        media = attrs.get("media-supported", [])
        if media:
            printer["paper_sizes"] = media
        if printer:
            caps["printer"] = printer
        return caps

    def supplies(self) -> list[dict[str, Any]]:
        try:
            attrs = self._printer_attributes()
        except PrinterUnavailable:
            return []
        names = attrs.get("marker-names", [])
        colours = attrs.get("marker-colors", [])
        levels = attrs.get("marker-levels", [])
        highs = attrs.get("marker-high-levels", [])
        result = []
        for index, name in enumerate(names):
            if index >= len(levels):
                break
            level = levels[index]
            high = highs[index] if index < len(highs) else 100
            # -1 and -2 mean "unknown" in IPP. Report only real values.
            if not isinstance(level, int) or level < 0 or not isinstance(high, int) or high <= 0:
                continue
            percent = min(100, round(level * 100 / high))
            colour = colours[index] if index < len(colours) else None
            result.append({"name": name, "colour": colour, "level": percent})
        return result

    # --- scanning

    def scan(self, *, source: str, colour: str, dpi: int) -> list[bytes]:
        return self._escl.scan(source, colour, dpi)

    # --- printing

    def print_file(self, data: bytes, mime: str, options: dict[str, Any]) -> str:
        suffix = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}.get(mime)
        if suffix is None:
            raise PrinterUnavailable("That file type cannot be printed.")
        args = ["lp", "-d", self.queue_name, "-t", str(options.get("name", "PrintOS job"))[:80]]
        copies = int(options.get("copies", 1))
        if not 1 <= copies <= 99:
            raise PrinterUnavailable("Copies must be between 1 and 99.")
        if copies > 1:
            args += ["-n", str(copies)]
        if options.get("duplex") == "long":
            args += ["-o", "sides=two-sided-long-edge"]
        mode = COLOUR_MODE.get(options.get("colour", "color"))
        if mode:
            args += ["-o", f"print-color-mode={mode}"]

        fd, path = tempfile.mkstemp(suffix=suffix, dir=self._scratch)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            result = self._run(args + [path], capture_output=True, text=True, timeout=30)
        finally:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        if result.returncode != 0:
            raise PrinterUnavailable("The printer did not accept the job: "
                                     + (result.stderr or "").strip()[:200])
        match = re.search(r"request id is (\S+)", result.stdout or "")
        if not match:
            raise PrinterUnavailable("The print system did not return a job number.")
        return match.group(1)

    def queue(self) -> list[dict[str, Any]]:
        result = self._run(["lpstat", "-o", self.queue_name], capture_output=True, text=True,
                           timeout=10)
        jobs = []
        for line in (result.stdout or "").splitlines():
            parts = line.split()
            if parts:
                jobs.append({"id": parts[0], "name": parts[0], "state": "pending"})
        return jobs

    def cancel(self, job_id: str) -> bool:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", job_id):
            return False
        result = self._run(["cancel", job_id], capture_output=True, text=True, timeout=10)
        return result.returncode == 0
