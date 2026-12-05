"""A small IPP 2.0 client: Get-Printer-Attributes and Print-Job, enough for PrintOS.

It talks to ipp-usb on localhost, which exposes the printer's IPP over the USB cable. Only the
attributes the UI needs are requested, and only values the printer returns are reported.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..errors import PrinterUnavailable

OP_PRINT_JOB = 0x0002
OP_GET_PRINTER_ATTRIBUTES = 0x000B

TAG_OPERATION = 0x01
TAG_JOB = 0x02
TAG_PRINTER = 0x04
TAG_END = 0x03

VALUE_TAGS = {
    0x13: "no-value", 0x21: "integer", 0x22: "boolean", 0x23: "enum",
    0x30: "octetString", 0x31: "dateTime", 0x32: "resolution", 0x33: "rangeOfInteger",
    0x35: "textWithLanguage", 0x36: "nameWithLanguage", 0x41: "text", 0x42: "name",
    0x44: "keyword", 0x45: "uri", 0x46: "uriScheme", 0x47: "charset", 0x48: "naturalLanguage",
    0x49: "mimeMediaType",
}


def _attr(tag: int, name: str, value: bytes) -> bytes:
    raw = name.encode("utf-8")
    return struct.pack(">BH", tag, len(raw)) + raw + struct.pack(">H", len(value)) + value


def _additional(tag: int, value: bytes) -> bytes:
    return struct.pack(">BH", tag, 0) + struct.pack(">H", len(value)) + value


def _text(tag: int, name: str, values: list[str]) -> bytes:
    out = b""
    for i, value in enumerate(values):
        encoded = value.encode("utf-8")
        out += _attr(tag, name, encoded) if i == 0 else _additional(tag, encoded)
    return out


def encode_request(operation: int, request_id: int, printer_uri: str,
                   attributes: list[bytes], *, job_group: bytes = b"") -> bytes:
    head = struct.pack(">BBHi", 2, 0, operation, request_id)
    operation_group = bytes([TAG_OPERATION]) + _text(0x47, "attributes-charset", ["utf-8"]) \
        + _text(0x48, "attributes-natural-language", ["en"]) \
        + _text(0x45, "printer-uri", [printer_uri]) + b"".join(attributes)
    return head + operation_group + job_group + bytes([TAG_END])


@dataclass
class IppResponse:
    status_code: int
    groups: list[dict[str, list[tuple[str, Any]]]] = field(default_factory=list)

    def printer(self) -> dict[str, list[Any]]:
        for group in self.groups:
            if group.get("_tag") == TAG_PRINTER:
                return {k: v for k, v in group.items() if k != "_tag"}
        return {}


def decode_response(data: bytes) -> IppResponse:
    if len(data) < 8:
        raise PrinterUnavailable("The printer returned an incomplete IPP response.")
    _major, _minor, status_code, _request_id = struct.unpack(">BBHi", data[:8])
    pos = 8
    groups: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    last_name: str | None = None
    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == TAG_END:
            break
        if tag < 0x10:  # group delimiter
            current = {"_tag": tag}
            groups.append(current)
            last_name = None
            continue
        if pos + 2 > len(data):
            break
        (name_len,) = struct.unpack(">H", data[pos:pos + 2])
        pos += 2
        name = data[pos:pos + name_len].decode("utf-8", "replace")
        pos += name_len
        (value_len,) = struct.unpack(">H", data[pos:pos + 2])
        pos += 2
        raw = data[pos:pos + value_len]
        pos += value_len
        if current is None:
            continue
        value = _decode_value(tag, raw)
        if name == "":
            name = last_name or ""
            if name:
                current.setdefault(name, []).append(value)
        else:
            current.setdefault(name, []).append(value)
            last_name = name
    return IppResponse(status_code=status_code, groups=groups)


def _decode_value(tag: int, raw: bytes) -> Any:
    if tag in (0x21, 0x23) and len(raw) == 4:
        return struct.unpack(">i", raw)[0]
    if tag == 0x22 and len(raw) == 1:
        return raw[0] == 1
    if tag in (0x41, 0x42, 0x44, 0x45, 0x47, 0x48, 0x49, 0x46):
        return raw.decode("utf-8", "replace")
    return raw


class IppClient:
    def __init__(self, url: str, timeout: float = 10.0, transport: httpx.BaseTransport | None = None):
        self.url = url
        self._client = httpx.Client(timeout=timeout, transport=transport)
        self._request_id = 0

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    def _post(self, body: bytes) -> IppResponse:
        try:
            resp = self._client.post(self.url, content=body,
                                     headers={"Content-Type": "application/ipp"})
        except httpx.HTTPError as err:
            raise PrinterUnavailable("The printer is not answering over USB.") from err
        if resp.status_code != 200:
            raise PrinterUnavailable(f"The printer returned HTTP {resp.status_code}.")
        parsed = decode_response(resp.content)
        if parsed.status_code >= 0x0400:
            raise PrinterUnavailable(f"The printer refused the request (IPP 0x{parsed.status_code:04x}).")
        return parsed

    def get_printer_attributes(self, requested: list[str]) -> dict[str, list[Any]]:
        body = encode_request(OP_GET_PRINTER_ATTRIBUTES, self._next_id(), self.url,
                              [_text(0x44, "requested-attributes", requested)])
        return self._post(body).printer()

    def print_job(self, document: bytes, mime: str, job_name: str) -> dict[str, Any]:
        body = encode_request(OP_PRINT_JOB, self._next_id(), self.url, [
            _text(0x42, "requesting-user-name", ["printos"]),
            _text(0x42, "job-name", [job_name]),
            _text(0x49, "document-format", [mime]),
        ]) + document
        # The document follows the end-of-attributes tag, which encode_request already wrote.
        parsed = self._post_raw(body)
        job_id = None
        for group in parsed.groups:
            if "job-id" in group:
                job_id = group["job-id"][0]
                break
        return {"job_id": str(job_id) if job_id is not None else None}

    def _post_raw(self, body: bytes) -> IppResponse:
        try:
            resp = self._client.post(self.url, content=body,
                                     headers={"Content-Type": "application/ipp"})
        except httpx.HTTPError as err:
            raise PrinterUnavailable("The printer is not answering over USB.") from err
        if resp.status_code != 200:
            raise PrinterUnavailable(f"The printer returned HTTP {resp.status_code}.")
        parsed = decode_response(resp.content)
        if parsed.status_code >= 0x0400:
            raise PrinterUnavailable(f"The printer refused the job (IPP 0x{parsed.status_code:04x}).")
        return parsed
