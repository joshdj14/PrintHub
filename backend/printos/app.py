"""The PrintOS HTTP API and the built UI.

Access rules
  * Recent scans, deleting and changing settings need the PIN session (X-Unlock header).
  * The person who just scanned gets a short token for that one scan (X-Scan-Token header),
    which lets them preview, email or share it without the PIN.
  * Phone upload links work once and expire after five minutes.
  * Every response says Cache-Control: no-store, so nothing is kept by the tablet.
  * There is no service worker.
"""

from __future__ import annotations

import io
import re
import secrets
import threading
import time
from datetime import datetime
from typing import Any, Callable, Literal

import qrcode
import qrcode.image.svg
from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .config import Settings
from .errors import BadRequest, NotFound, PrintOSError, StoreUnavailable
from .mail import Mailer
from .pin import PinGuard
from .pdf import pages_to_pdf
from .printer.base import Printer
from .share import ShareLinks
from .spool import ScanSpool
from .store import MemoryStore, PostgresStore
from .uploads import PhoneUploads, sniff_type
from .validation import check_email, check_name

DRAFT_TTL = 900  # two-sided scans: fronts and backs must be done within 15 minutes
SCAN_TOKEN_TTL = 900
MAX_EMAIL_PAGES = 40
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,80}$")
SECURITY_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": ("default-src 'self'; img-src 'self' data: blob:; "
                                "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                                "frame-ancestors 'none'"),
}


class NeedsPin(PrintOSError):
    status = 401


# ---------------------------------------------------------------- request bodies

class ScanStart(BaseModel):
    source: Literal["auto", "feeder", "glass"] = "auto"
    colour: Literal["color", "gray", "bw"] = "color"
    dpi: Literal[150, 300, 600] = 300
    duplex: Literal["none", "manual", "native"] = "none"
    name: str | None = Field(default=None, max_length=80)


class Finish(BaseModel):
    back_order: Literal["reverse", "same"] = "reverse"


class EmailBody(BaseModel):
    to: list[str] = Field(min_length=1, max_length=10)
    message: str = Field(default="", max_length=2000)


class PinBody(BaseModel):
    pin: str


class PinChange(BaseModel):
    old: str
    new: str


class FavouriteBody(BaseModel):
    name: str = Field(max_length=80)
    email: str = Field(max_length=254)


class CopyBody(BaseModel):
    copies: int = Field(default=1, ge=1, le=99)
    colour: Literal["color", "gray", "bw"] = "color"
    source: Literal["auto", "feeder", "glass"] = "auto"


class PrintOptions(BaseModel):
    copies: int = Field(default=1, ge=1, le=99)
    duplex: Literal["none", "long"] = "none"
    colour: Literal["color", "gray"] = "color"
    name: str = Field(default="Phone upload", max_length=80)


def _default_network_name() -> str | None:
    import shutil
    import subprocess

    if shutil.which("iwgetid") is None:
        return None
    result = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=3)
    name = result.stdout.strip()
    return name or None


def create_app(settings: Settings | None = None, *, store=None, printer: Printer | None = None,
               mailer: Mailer | None = None, clock: Callable[[], float] = time.time,
               network_name: Callable[[], str | None] = _default_network_name) -> FastAPI:
    settings = settings or Settings.from_env()
    if store is None:
        store = (PostgresStore(settings.db_url, settings.db_ca_file) if settings.db_url
                 else MemoryStore(clock))
    if printer is None:
        if settings.printer == "simulated":
            from .printer.simulated import SimulatedPrinter

            printer = SimulatedPrinter()
        else:
            from .printer.ippusb import IppUsbPrinter

            printer = IppUsbPrinter(settings.escl_url, settings.ipp_url, settings.cups_queue)
    mailer = mailer or Mailer(settings.smtp_host, settings.smtp_port, settings.smtp_user,
                              settings.smtp_password, settings.smtp_from)

    pins = PinGuard(store, clock=clock, max_failures=settings.pin_max_failures,
                    lock_seconds=settings.pin_lock_seconds,
                    unlock_ttl_seconds=settings.unlock_ttl_seconds)
    uploads = PhoneUploads(clock, ttl_seconds=settings.qr_ttl_seconds)
    share = ShareLinks(clock, ttl_seconds=settings.qr_ttl_seconds)
    spool = ScanSpool(settings.spool_limit_bytes)
    lock = threading.RLock()
    drafts: dict[str, dict[str, Any]] = {}
    scan_tokens: dict[str, dict[str, Any]] = {}
    settings_cache: dict[str, Any] = {}

    app = FastAPI(title="PrintOS", version=__version__, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.store = store
    app.state.printer = printer
    app.state.spool = spool

    @app.middleware("http")
    async def no_caching(request: Request, call_next):
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers[key] = value
        return response

    @app.exception_handler(PrintOSError)
    async def printos_error(request: Request, exc: PrintOSError):
        body: dict[str, Any] = {"error": str(exc)}
        if hasattr(exc, "retry_after"):
            body["retry_after"] = exc.retry_after
        return JSONResponse(status_code=exc.status, content=body)

    # ------------------------------------------------------------ helpers

    def unlocked(request: Request) -> bool:
        return pins.is_unlocked(request.headers.get("X-Unlock"))

    def require_pin(request: Request) -> None:
        if not unlocked(request):
            raise NeedsPin("Enter the PIN to continue.")

    def flush_spool() -> None:
        try:
            spool.flush(store)
        except StoreUnavailable:
            pass

    def server_reachable() -> bool:
        try:
            store.ping()
            return True
        except StoreUnavailable:
            return False

    def log(text: str) -> None:
        try:
            store.add_activity(text)
        except StoreUnavailable:
            pass

    def new_scan_token(scan_id: str) -> str:
        token = secrets.token_urlsafe(24)
        with lock:
            now = clock()
            for key in [k for k, v in scan_tokens.items() if v["expires"] <= now]:
                del scan_tokens[key]
            scan_tokens[token] = {"scan_id": scan_id, "expires": now + SCAN_TOKEN_TTL}
        return token

    def can_see_scan(request: Request, scan_id: str) -> bool:
        if unlocked(request):
            return True
        token = request.headers.get("X-Scan-Token")
        with lock:
            entry = scan_tokens.get(token or "")
        return bool(entry and entry["scan_id"] == scan_id and entry["expires"] > clock())

    def find_scan(scan_id: str) -> dict[str, Any] | None:
        waiting = spool.get(scan_id)
        if waiting is not None:
            return {**_summary_of(waiting), "waiting": True}
        return store.get_scan(scan_id)

    def find_page(scan_id: str, page_no: int) -> tuple[str, bytes] | None:
        waiting = spool.get(scan_id)
        if waiting is not None:
            for page in waiting["pages"]:
                if page["page_no"] == page_no:
                    return page["mime_type"], page["data"]
            return None
        return store.get_page(scan_id, page_no)

    def save_scan(name: str, pages: list[dict[str, Any]], dpi: int, colour: str,
                  duplex: str) -> dict[str, Any]:
        """Save to the home server. If it is unreachable, keep the scan in the RAM spool."""
        try:
            scan = store.add_scan(name=name, pages=pages, dpi=dpi, colour=colour, duplex=duplex)
            log(f"Scanned {len(pages)} page{'s' if len(pages) != 1 else ''}: {name}")
            return {**scan, "waiting": False}
        except StoreUnavailable:
            record = {"id": _new_id(), "name": name, "created_at": clock(), "pages": pages,
                      "dpi": dpi, "colour": colour, "duplex": duplex}
            spool.add(record)
            return {**_summary_of(spool.get(record["id"])), "waiting": True}

    def page_source(source: str) -> str:
        if source != "auto":
            return source
        status = printer.status()
        return "feeder" if status.get("feeder_loaded") is True else "glass"

    # ------------------------------------------------------------ health and status

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.get("/api/status")
    def status():
        reachable = server_reachable()
        if reachable:
            with lock:
                flush_spool()
        return {
            "printer": printer.status(),
            "server": {"reachable": reachable, "waiting_scans": len(spool)},
            "email": {"configured": mailer.configured},
            "network": network_name(),
            "share_name": _share_name(),
        }

    def _share_name() -> str | None:
        try:
            return store.settings()["share_name"]
        except StoreUnavailable:
            return settings_cache.get("share_name")

    @app.get("/api/capabilities")
    def capabilities():
        return printer.capabilities()

    @app.get("/api/supplies")
    def supplies():
        return {"supplies": printer.supplies()}

    # ------------------------------------------------------------ scanning

    @app.post("/api/scan")
    def start_scan(body: ScanStart):
        with lock:
            flush_spool()
        if body.duplex == "native":
            # Built later, after the printer reports AdfDuplex on the real hardware.
            raise BadRequest("Native two-sided scanning is not available yet. Use manual.")
        source = page_source(body.source)
        if body.duplex == "manual" and source != "feeder":
            raise BadRequest("Two-sided scanning needs paper in the feeder.")
        name = body.name.strip() if body.name else _default_name()
        if body.duplex == "manual":
            fronts = printer.scan(source="feeder", colour=body.colour, dpi=body.dpi)
            draft_id = _new_id()
            with lock:
                now = clock()
                for key in [k for k, v in drafts.items() if v["expires"] <= now]:
                    del drafts[key]
                drafts[draft_id] = {"source": source, "colour": body.colour, "dpi": body.dpi,
                                    "name": name, "fronts": fronts, "backs": None,
                                    "expires": now + DRAFT_TTL}
            return {"stage": "front_done", "draft_id": draft_id, "front_count": len(fronts),
                    "flip_needed": True}
        pages = printer.scan(source=source, colour=body.colour, dpi=body.dpi)
        records = [{"side": None, "mime_type": "image/jpeg", "data": p, "page_no": i}
                   for i, p in enumerate(pages, start=1)]
        saved = save_scan(name, _renumber(records), body.dpi, body.colour, body.duplex)
        return {"stage": "done", "scan": saved, "scan_token": new_scan_token(saved["id"])}

    @app.post("/api/scan/{draft_id}/back")
    def scan_backs(draft_id: str):
        with lock:
            draft = drafts.get(draft_id)
            if draft is None or draft["expires"] <= clock():
                raise NotFound("That scan has expired. Start it again.")
        backs = printer.scan(source="feeder", colour=draft["colour"], dpi=draft["dpi"])
        with lock:
            draft["backs"] = backs
        return {"stage": "back_done", "front_count": len(draft["fronts"]),
                "back_count": len(backs),
                "counts_match": len(backs) == len(draft["fronts"])}

    @app.get("/api/scan/{draft_id}/order")
    def scan_order(draft_id: str, back_order: Literal["reverse", "same"] = "reverse"):
        with lock:
            draft = drafts.get(draft_id)
        if draft is None or draft["backs"] is None:
            raise NotFound("Scan the backs first.")
        return {"order": _interleave(len(draft["fronts"]), len(draft["backs"]), back_order)}

    @app.post("/api/scan/{draft_id}/finish")
    def finish_scan(draft_id: str, body: Finish):
        with lock:
            draft = drafts.pop(draft_id, None)
        if draft is None or draft["expires"] <= clock():
            raise NotFound("That scan has expired. Start it again.")
        if draft["backs"] is None:
            raise BadRequest("Scan the backs before finishing.")
        order = _interleave(len(draft["fronts"]), len(draft["backs"]), body.back_order)
        backs = draft["backs"] if body.back_order == "same" else list(reversed(draft["backs"]))
        records = []
        for side, index in order:
            data = draft["fronts"][index] if side == "front" else backs[index]
            records.append({"side": side, "mime_type": "image/jpeg", "data": data})
        saved = save_scan(draft["name"], _renumber(records), draft["dpi"], draft["colour"],
                          "manual")
        warning = None
        if len(draft["fronts"]) != len(draft["backs"]):
            warning = (f"{len(draft['fronts'])} fronts and {len(draft['backs'])} backs were "
                       "scanned. Check the order.")
        return {"stage": "done", "scan": saved, "warning": warning,
                "scan_token": new_scan_token(saved["id"])}

    @app.delete("/api/scan/{draft_id}")
    def cancel_draft(draft_id: str):
        with lock:
            drafts.pop(draft_id, None)
        return {"ok": True}

    # ------------------------------------------------------------ recent scans

    @app.get("/api/scans")
    def list_scans(request: Request):
        require_pin(request)
        with lock:
            flush_spool()
        return {"scans": store.list_scans() + spool.summaries()}

    @app.get("/api/scans/{scan_id}")
    def get_scan(scan_id: str, request: Request):
        if not can_see_scan(request, scan_id):
            raise NeedsPin("Enter the PIN to continue.")
        scan = find_scan(scan_id)
        if scan is None:
            raise NotFound("That scan has expired or does not exist.")
        return scan

    @app.get("/api/scans/{scan_id}/pages/{page_no}")
    def get_page(scan_id: str, page_no: int, request: Request):
        if not can_see_scan(request, scan_id):
            raise NeedsPin("Enter the PIN to continue.")
        found = find_page(scan_id, page_no)
        if found is None:
            raise NotFound("That page is not available.")
        mime, data = found
        return Response(content=data, media_type=mime)

    @app.post("/api/scans/{scan_id}/phone-link")
    def phone_link(scan_id: str, request: Request):
        if not can_see_scan(request, scan_id):
            raise NeedsPin("Enter the PIN to continue.")
        scan = find_scan(scan_id)
        if scan is None:
            raise NotFound("That scan has expired or does not exist.")
        link = share.create(scan_id, len(scan["pages"]))
        url = f"{settings.public_base_url.rstrip('/')}/share/{link['token']}"
        return {"url": url, "expires_at": link["expires_at"], "qr_svg": _qr_svg(url)}

    @app.get("/share/{token}", response_class=HTMLResponse)
    def share_page(token: str):
        if not TOKEN_RE.match(token):
            return HTMLResponse(_upload_html("This link is not valid."), status_code=404)
        link = share.get(token)
        scan = find_scan(link["scan_id"])
        if scan is None:
            raise NotFound("That scan has expired or does not exist.")
        items = "".join(
            f'<li><a href="/share/{token}/{p["page_no"]}" download>Page {p["page_no"]}</a></li>'
            for p in scan["pages"])
        return HTMLResponse(_upload_html(f"<ul>{items}</ul><p>Tap a page to save it. "
                                         "This link works once for each page and expires in five minutes.</p>"))

    @app.get("/share/{token}/{page_no}")
    def share_download(token: str, page_no: int):
        if not TOKEN_RE.match(token):
            raise NotFound("This link is not valid.")
        link = share.get(token)
        found = find_page(link["scan_id"], page_no)
        if found is None:
            raise NotFound("That page is not available.")
        mime, data = found
        share.mark_page(token, page_no)
        ext = "jpg" if mime == "image/jpeg" else "pdf" if mime == "application/pdf" else "png"
        return Response(content=data, media_type=mime, headers={
            "Content-Disposition": f'attachment; filename="scan-page-{page_no}.{ext}"'})

    @app.delete("/api/scans/{scan_id}")
    def delete_scan(scan_id: str, request: Request):
        require_pin(request)
        if spool.get(scan_id) is not None:
            spool.remove(scan_id)
            return {"ok": True}
        if not store.delete_scan(scan_id):
            raise NotFound("That scan has already gone.")
        log("Scan deleted")
        return {"ok": True}

    @app.post("/api/scans/{scan_id}/email")
    def email_scan(scan_id: str, body: EmailBody, request: Request):
        if not can_see_scan(request, scan_id):
            raise NeedsPin("Enter the PIN to continue.")
        recipients = [check_email(a) for a in body.to]
        scan = find_scan(scan_id)
        if scan is None:
            raise NotFound("That scan has expired or does not exist.")
        if len(scan["pages"]) > MAX_EMAIL_PAGES:
            raise BadRequest(f"Email sends up to {MAX_EMAIL_PAGES} pages. Save fewer pages.")
        attachments = []
        base = _safe_filename(scan["name"])
        for page in scan["pages"]:
            found = find_page(scan_id, page["page_no"])
            if found is None:
                raise NotFound("A page of that scan is no longer available.")
            mime, data = found
            ext = "jpg" if mime == "image/jpeg" else mime.split("/")[-1]
            attachments.append((f"{base}-{page['page_no']}.{ext}", mime, data))
        mailer.send(recipients, f"Scan: {scan['name']}", body.message or "Your scan is attached.",
                    attachments)
        log(f"Scan emailed to {len(recipients)} recipient{'s' if len(recipients) != 1 else ''}")
        return {"ok": True, "sent_to": recipients}

    # ------------------------------------------------------------ PIN

    @app.get("/api/pin/state")
    def pin_state(request: Request):
        return {"set": pins.is_set(), "unlocked": unlocked(request)}

    @app.post("/api/pin/set")
    def set_pin(body: PinBody):
        pins.set_pin(body.pin)
        return {"ok": True}

    @app.post("/api/pin/unlock")
    def unlock(body: PinBody):
        token = pins.unlock(body.pin)
        return {"token": token, "expires_in": settings.unlock_ttl_seconds}

    @app.post("/api/pin/lock")
    def lock_session(request: Request):
        pins.lock(request.headers.get("X-Unlock"))
        return {"ok": True}

    @app.post("/api/pin/change")
    def change_pin(body: PinChange, request: Request):
        require_pin(request)
        pins.change_pin(body.old, body.new)
        return {"ok": True}

    # ------------------------------------------------------------ settings and favourites

    @app.get("/api/settings")
    def get_settings():
        try:
            values = store.settings()
        except StoreUnavailable:
            if not settings_cache:
                raise
            return {**settings_cache, "cached": True}
        settings_cache.clear()
        settings_cache.update(values)
        return {**values, "cached": False}

    @app.put("/api/settings")
    def put_settings(body: dict[str, Any], request: Request):
        require_pin(request)
        for key, value in body.items():
            store.set_setting(key, value)
        return get_settings()

    @app.get("/api/favourites")
    def list_favourites():
        return {"favourites": store.favourites()}

    @app.post("/api/favourites")
    def add_favourite(body: FavouriteBody):
        name = check_name(body.name, "Name")
        email = check_email(body.email)
        return store.add_favourite(name, email)

    @app.delete("/api/favourites/{favourite_id}")
    def delete_favourite(favourite_id: int):
        if not store.delete_favourite(favourite_id):
            raise NotFound("That favourite has already gone.")
        return {"ok": True}

    @app.get("/api/activity")
    def activity():
        return {"activity": store.recent_activity(20)}

    # ------------------------------------------------------------ printing

    @app.post("/api/print/qr")
    def print_qr(body: PrintOptions):
        link = uploads.create(body.model_dump())
        url = f"{settings.public_base_url.rstrip('/')}/upload/{link['token']}"
        return {"url": url, "expires_at": link["expires_at"], "qr_svg": _qr_svg(url)}

    @app.get("/upload/{token}", response_class=HTMLResponse)
    def upload_page(token: str):
        if not TOKEN_RE.match(token):
            return HTMLResponse(_upload_html("This link is not valid."), status_code=404)
        return HTMLResponse(_upload_html(None, token))

    @app.post("/api/upload/{token}", response_class=HTMLResponse)
    async def upload(token: str, file: UploadFile = File(...)):
        if not TOKEN_RE.match(token):
            return HTMLResponse(_upload_html("This link is not valid."), status_code=404)
        with lock:
            options = uploads.peek(token)
        data = await file.read(settings.upload_limit_bytes + 1)
        if len(data) > settings.upload_limit_bytes:
            return HTMLResponse(_upload_html("That file is too large."), status_code=413)
        mime = sniff_type(data)
        with lock:
            uploads.take(token)
        printer.print_file(data, mime, {"name": options["name"], "copies": options["copies"],
                                        "duplex": options["duplex"],
                                        "colour": options["colour"]})
        del data  # the upload is not kept once it has been handed to the printer
        log(f"Printed from phone: {options['name']}")
        return HTMLResponse(_upload_html("Sent to the printer."))

    @app.post("/api/copy")
    def copy(body: CopyBody):
        with lock:
            flush_spool()
        source = page_source(body.source)
        pages = printer.scan(source=source, colour=body.colour, dpi=300)
        document = pages_to_pdf(pages)
        job = printer.print_file(document, "application/pdf", {
            "name": "Copy", "copies": body.copies, "duplex": "none",
            "colour": "gray" if body.colour in ("gray", "bw") else "color"})
        del document
        log(f"Copied {len(pages)} page{'s' if len(pages) != 1 else ''}")
        return {"job_id": job, "pages": len(pages), "copies": body.copies}

    @app.get("/api/print/queue")
    def queue():
        return {"jobs": printer.queue()}

    @app.delete("/api/print/queue/{job_id}")
    def cancel_job(job_id: str):
        if not printer.cancel(job_id):
            raise NotFound("That job is no longer in the queue.")
        return {"ok": True}

    # ------------------------------------------------------------ the UI

    if settings.static_dir:
        app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="ui")

    return app


# ---------------------------------------------------------------- module helpers

def _qr_svg(url: str) -> str:
    image = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage)
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue().decode("utf-8")


def _new_id() -> str:
    import uuid

    return str(uuid.uuid4())


def _default_name() -> str:
    return "Scan " + datetime.now().strftime("%d %b %Y %H:%M")


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")
    return (cleaned or "scan")[:60]


def _renumber(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(r, page_no=i) for i, r in enumerate(records, start=1)]


def _interleave(front_count: int, back_count: int, back_order: str) -> list[tuple[str, int]]:
    """Front page i is followed by back page i. With reverse order, the backs were scanned from
    the flipped stack, so back i is the i-th from the end. Returns (side, index) pairs."""
    order: list[tuple[str, int]] = []
    for i in range(max(front_count, back_count)):
        if i < front_count:
            order.append(("front", i))
        if i < back_count:
            order.append(("back", i))
    return order


def _summary_of(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"], "name": record["name"], "created_at": record["created_at"],
        "expires_at": None, "format": "jpg", "resolution_dpi": record["dpi"],
        "colour_mode": record["colour"], "duplex": record["duplex"],
        "page_count": len(record["pages"]), "size_bytes": record["size_bytes"],
        "pages": [{"page_no": p["page_no"], "side": p["side"], "mime_type": p["mime_type"]}
                  for p in record["pages"]],
    }


def _upload_html(message: str | None, token: str | None = None) -> str:
    if message is not None:
        body = f"<p>{message}</p>"
    else:
        body = (
            '<form method="post" enctype="multipart/form-data" '
            f'action="/api/upload/{token}">'
            '<p><input type="file" name="file" accept="application/pdf,image/jpeg,image/png" required></p>'
            '<p><button type="submit">Print this file</button></p></form>'
        )
    return ("<!doctype html><html><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>PrintOS</title></head><body style=\"font-family:sans-serif;font-size:20px;"
            f"padding:24px\"><h1>PrintOS</h1>{body}</body></html>")
