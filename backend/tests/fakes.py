"""Test doubles. ScriptedPrinter returns the pages a test asks for, so page order can be checked."""

from printos.errors import PrinterUnavailable


class ScriptedPrinter:
    def __init__(self):
        self.feeder_loaded = True
        self.feeder_reports_state = True
        self.next_pages: list[list[bytes]] = []  # each scan call pops one of these
        self.scan_calls: list[dict] = []
        self.prints: list[tuple[bytes, str, dict]] = []
        self.jobs: list[dict] = []
        self.supply_levels = [{"name": "Black", "colour": "#000000", "level": 50}]

    def status(self):
        return {"model": "Fake 7600", "state": "ready",
                "feeder_loaded": self.feeder_loaded if self.feeder_reports_state else None,
                "reasons": []}

    def capabilities(self):
        return {"scanner": {"glass": True, "feeder": True, "resolutions": [150, 300, 600],
                            "colour_modes": ["color", "gray", "bw"]},
                "printer": {"colour": True, "duplex": True, "paper_sizes": ["A4"]}}

    def supplies(self):
        return list(self.supply_levels)

    def scan(self, *, source, colour, dpi):
        self.scan_calls.append({"source": source, "colour": colour, "dpi": dpi})
        if source == "feeder" and not self.feeder_loaded:
            raise PrinterUnavailable("The feeder is empty. Load paper and try again.")
        if self.next_pages:
            return self.next_pages.pop(0)
        return [b"\xff\xd8\xff default-page"]

    def print_file(self, data, mime, options):
        self.prints.append((data, mime, dict(options)))
        job_id = f"PrintOS-{len(self.prints)}"
        self.jobs.append({"id": job_id, "name": options.get("name", "job"), "state": "pending"})
        return job_id

    def queue(self):
        return list(self.jobs)

    def cancel(self, job_id):
        before = len(self.jobs)
        self.jobs = [j for j in self.jobs if j["id"] != job_id]
        return len(self.jobs) != before


class RecordingMailer:
    configured = True

    def __init__(self):
        self.sent: list[dict] = []

    def send(self, recipients, subject, body, attachments):
        self.sent.append({"to": list(recipients), "subject": subject, "body": body,
                          "attachments": list(attachments)})
