"""Errors the API turns into HTTP responses."""


class PrintOSError(Exception):
    """Base class. `status` is the HTTP status the API uses for it."""

    status = 500


class StoreUnavailable(PrintOSError):
    """The home server (PostgreSQL) cannot be reached. Printing and copying still work."""

    status = 503


class PrinterUnavailable(PrintOSError):
    """The printer is not reachable, or the request needs something it does not report."""

    status = 503


class NotFound(PrintOSError):
    status = 404


class BadRequest(PrintOSError):
    status = 400


class Locked(PrintOSError):
    """Too many wrong PINs. `retry_after` is in seconds."""

    status = 429

    def __init__(self, retry_after: int):
        super().__init__(f"Locked for {retry_after} seconds")
        self.retry_after = retry_after
