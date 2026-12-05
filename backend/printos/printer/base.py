"""The printer interface. The API depends only on this, so the simulator and the real adapter are
interchangeable.

Rule from the design: report only what the printer reports. A value that is missing from the
printer's answer is None or absent, never a guess. The UI hides anything that is None.
"""

from __future__ import annotations

from typing import Any, Protocol


class Printer(Protocol):
    def status(self) -> dict[str, Any]:
        """{"model": str|None, "state": "ready"|"sleeping"|"busy"|"offline",
        "feeder_loaded": bool|None, "reasons": [str]}"""

    def capabilities(self) -> dict[str, Any]:
        """{"scanner": {...}|None, "printer": {...}|None}. Scanner keys: glass, feeder,
        adf_duplex, resolutions (ints), colour_modes (strings). Printer keys: colour, duplex,
        paper_sizes. A key the printer did not report is absent."""

    def supplies(self) -> list[dict[str, Any]]:
        """[{"name": str, "colour": str|None, "level": int 0-100}] for every ink or toner the
        printer reports a level for. Empty when none are reported."""

    def scan(self, *, source: str, colour: str, dpi: int) -> list[bytes]:
        """Scan the feeder (source "feeder") or the glass ("glass"). Returns one JPEG per page.
        Raises PrinterUnavailable when the feeder is empty or the scanner is busy."""

    def print_file(self, data: bytes, mime: str, options: dict[str, Any]) -> str:
        """Queue a print job and return its job id. The caller deletes its copy of the data."""

    def queue(self) -> list[dict[str, Any]]:
        """[{"id": str, "name": str, "state": str}] for pending jobs."""

    def cancel(self, job_id: str) -> bool:
        """Cancel a pending job. Returns False when it is no longer in the queue."""
