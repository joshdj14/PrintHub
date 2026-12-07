"""Runtime settings, read from environment variables.

The production values live in /etc/printos/printos.env on the print server (installed by
installer/install.sh). Tests and development use the defaults, which need no database and no
printer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class Settings:
    # PostgreSQL on the home server. None = in-memory store (tests and local development only).
    db_url: str | None = None
    db_ca_file: str | None = None  # server.crt copied from the home server

    # "simulated" (no hardware) or "ipp-usb" (the real printer through ipp-usb and CUPS).
    printer: str = "simulated"
    escl_url: str = "http://localhost:60000/eSCL"
    ipp_url: str = "http://localhost:60000/ipp/print"
    cups_queue: str = "PrintOS"

    # Memory limits. The print server has 1 GB of RAM.
    spool_limit_bytes: int = 64 * 1024 * 1024  # scans waiting for the home server
    upload_limit_bytes: int = 50 * 1024 * 1024  # one print upload

    # Phone upload links, PIN lockout and the unlocked session on the Recent screen.
    qr_ttl_seconds: int = 300
    pin_max_failures: int = 5
    pin_lock_seconds: int = 300
    unlock_ttl_seconds: int = 300

    # Scan-to-email. Optional: without SMTP the email button reports that it is not set up.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None

    # Used to build the phone upload link shown as a QR code.
    public_base_url: str = "http://printos.local:8080"

    # The built UI. None = no UI served (API only).
    static_dir: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        def get(name: str, default: str | None = None) -> str | None:
            value = env.get(name)
            return value if value not in (None, "") else default

        def num(name: str, default: int) -> int:
            value = get(name)
            return int(value) if value is not None else default

        return cls(
            db_url=get("PRINTOS_DB_URL"),
            db_ca_file=get("PRINTOS_DB_CA_FILE"),
            printer=get("PRINTOS_PRINTER", "simulated"),
            escl_url=get("PRINTOS_ESCL_URL", cls.escl_url),
            ipp_url=get("PRINTOS_IPP_URL", cls.ipp_url),
            cups_queue=get("PRINTOS_CUPS_QUEUE", cls.cups_queue),
            spool_limit_bytes=num("PRINTOS_SPOOL_LIMIT_BYTES", cls.spool_limit_bytes),
            upload_limit_bytes=num("PRINTOS_UPLOAD_LIMIT_BYTES", cls.upload_limit_bytes),
            qr_ttl_seconds=num("PRINTOS_QR_TTL_SECONDS", cls.qr_ttl_seconds),
            pin_max_failures=num("PRINTOS_PIN_MAX_FAILURES", cls.pin_max_failures),
            pin_lock_seconds=num("PRINTOS_PIN_LOCK_SECONDS", cls.pin_lock_seconds),
            unlock_ttl_seconds=num("PRINTOS_UNLOCK_TTL_SECONDS", cls.unlock_ttl_seconds),
            smtp_host=get("PRINTOS_SMTP_HOST"),
            smtp_port=num("PRINTOS_SMTP_PORT", cls.smtp_port),
            smtp_user=get("PRINTOS_SMTP_USER"),
            smtp_password=get("PRINTOS_SMTP_PASSWORD"),
            smtp_from=get("PRINTOS_SMTP_FROM"),
            public_base_url=get("PRINTOS_PUBLIC_BASE_URL", cls.public_base_url),
            static_dir=get("PRINTOS_STATIC_DIR"),
        )
