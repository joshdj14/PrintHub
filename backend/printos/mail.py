"""Scan-to-email over SMTP, sent from the print server. No cloud service."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage
from typing import Callable

from .errors import PrintOSError
from .validation import check_email


class EmailUnavailable(PrintOSError):
    status = 503


class Mailer:
    def __init__(self, host: str | None, port: int = 587, user: str | None = None,
                 password: str | None = None, sender: str | None = None,
                 smtp_factory: Callable[..., smtplib.SMTP] = smtplib.SMTP):
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.sender = sender
        self._smtp = smtp_factory

    @property
    def configured(self) -> bool:
        return bool(self.host and self.sender)

    def send(self, recipients: list[str], subject: str, body: str,
             attachments: list[tuple[str, str, bytes]]) -> None:
        if not self.configured:
            raise EmailUnavailable("Email is not set up on this system yet.")
        if not recipients:
            raise EmailUnavailable("Choose at least one recipient.")
        for address in recipients:
            check_email(address)

        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = ", ".join(recipients)
        message["Subject"] = subject
        message.set_content(body)
        for filename, mime, data in attachments:
            maintype, subtype = mime.split("/", 1)
            message.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)

        try:
            with self._smtp(self.host, self.port, timeout=20) as smtp:
                smtp.ehlo()
                if self.port != 25:
                    smtp.starttls()
                    smtp.ehlo()
                if self.user:
                    smtp.login(self.user, self.password or "")
                smtp.send_message(message)
        except (smtplib.SMTPException, OSError) as err:
            raise EmailUnavailable("The email could not be sent. Check the mail settings.") from err
