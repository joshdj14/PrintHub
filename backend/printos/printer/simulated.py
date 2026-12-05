"""A simulated HP Smart Tank 7600 series, for development and tests without hardware.

The defaults match what the design says the real machine is like: single-sided feeder (no
AdfDuplex), four ink levels, glass and feeder. Everything can be changed in a test to exercise
the UI rules (empty feeder, low ink, asleep, a different model).
"""

from __future__ import annotations

import io
import itertools
from dataclasses import dataclass, field
from typing import Any

from PIL import Image

from ..errors import PrinterUnavailable


@dataclass
class SimulatedPrinter:
    model: str = "HP Smart Tank 7600 series (simulated)"
    feeder_loaded: bool = True
    asleep: bool = False
    feeder_pages: int = 2  # internal only: never shown to the user (design rule)
    adf_duplex: bool = False  # the 7600 feeder is single-sided
    report_adf_duplex: bool = True  # whether the simulated printer reports the capability at all
    ink: dict[str, int] = field(default_factory=lambda: {
        "Black": 72, "Cyan": 55, "Magenta": 40, "Yellow": 88})
    _jobs: list[dict[str, Any]] = field(default_factory=list)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def status(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "state": "sleeping" if self.asleep else "ready",
            "feeder_loaded": self.feeder_loaded,
            "reasons": [],
        }

    def capabilities(self) -> dict[str, Any]:
        scanner: dict[str, Any] = {
            "glass": True,
            "feeder": True,
            "resolutions": [150, 300, 600],
            "colour_modes": ["color", "gray", "bw"],
        }
        if self.report_adf_duplex and self.adf_duplex:
            scanner["adf_duplex"] = True
        return {
            "scanner": scanner,
            "printer": {"colour": True, "duplex": True, "paper_sizes": ["A4", "Letter"]},
        }

    def supplies(self) -> list[dict[str, Any]]:
        return [{"name": name, "colour": name.lower(), "level": level}
                for name, level in self.ink.items()]

    def scan(self, *, source: str, colour: str, dpi: int) -> list[bytes]:
        if source not in ("feeder", "glass"):
            raise ValueError("source must be feeder or glass")
        if self.asleep:
            raise PrinterUnavailable("The printer is asleep. Wake it and try again.")
        if source == "feeder":
            if not self.feeder_loaded:
                raise PrinterUnavailable("The feeder is empty. Load paper and try again.")
            count = self.feeder_pages
        else:
            count = 1
        return [self._page(colour, dpi, n) for n in range(count)]

    @staticmethod
    def _page(colour: str, dpi: int, number: int) -> bytes:
        # A small placeholder image. Real scans come from the printer.
        width, height = max(16, int(8.27 * dpi) // 8), max(16, int(11.69 * dpi) // 8)
        mode = "L" if colour in ("gray", "bw") else "RGB"
        image = Image.new(mode, (width, height), 255 if mode == "L" else (250, 250, 250))
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=80)
        return out.getvalue()

    def print_file(self, data: bytes, mime: str, options: dict[str, Any]) -> str:
        if self.asleep:
            raise PrinterUnavailable("The printer is asleep. Wake it and try again.")
        job_id = str(next(self._ids))
        self._jobs.append({"id": job_id, "name": options.get("name", "Print job"),
                           "state": "pending", "bytes": len(data)})
        return job_id

    def queue(self) -> list[dict[str, Any]]:
        return [{"id": j["id"], "name": j["name"], "state": j["state"]} for j in self._jobs]

    def cancel(self, job_id: str) -> bool:
        before = len(self._jobs)
        self._jobs = [j for j in self._jobs if j["id"] != job_id]
        return len(self._jobs) != before

    # Test helper: the simulator's "printer finishes a job" action.
    def finish_jobs(self) -> None:
        self._jobs.clear()
