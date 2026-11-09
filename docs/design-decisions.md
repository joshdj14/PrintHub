# PrintHub design decisions

PrintHub is a Raspberry Pi 3B+ print and scan server for an HP Smart Tank 7600 series printer, with a touch-friendly web UI for a cheap tablet. The goal is to replace HP Smart: no sign-in, no terms, no cloud, no random resets.

`mock/index.html` is a clickable prototype of the UI with fake data. Open it in a browser. The "Prototype controls" bar at the bottom of each screen simulates printer states.

## Connection

- The printer is connected to the Pi by **USB only**.
- Printer Wi-Fi, Ethernet, HP Smart, Web Services/ePrint and firmware auto-update are turned off.
- For firmware updates ("maintenance mode"), turn the printer's Wi-Fi on from its own touchscreen, update, then turn it off again.
- Transport is IPP-over-USB through the `ipp-usb` daemon, which exposes IPP printing and eSCL scanning at `localhost:60000`. CUPS and the app both use it.
- Fallback if the 7600 does not expose IPP-USB: HPLIP with the SANE `hpaio` backend. Keep the scanner behind an interface so either path works.
- Risk to check first: if the printer was activated with HP+, it may require the cloud.

Checks to run before building:

```
lsusb -v -d 03f0: 2>/dev/null | grep -E "bInterfaceClass|bInterfaceProtocol"   # class 7, protocol 4 = IPP-USB
sudo apt install ipp-usb
curl http://localhost:60000/eSCL/ScannerCapabilities                          # look for AdfDuplex
```

## Hardware and OS

- Raspberry Pi 3B+ is enough for print, scan and email at 150 to 300 dpi.
- OCR, 600 dpi colour assembly and Office printing are slow or unsuitable on 1 GB of RAM. Upgrade to a Pi 4 or 5 if those matter. Keep heavy features optional and off by default.
- OS: Raspberry Pi OS Lite (64-bit) or DietPi. Both are Debian-based. The setup script should be Debian-generic.
- Prefer a USB SSD or an endurance SD card, because scans are written continuously.

## Scanning

- Source is Auto by default: feeder if paper is loaded (eSCL `ScannerAdfLoaded`), otherwise glass. Feeder and glass can also be chosen.
- The ADF is single-sided, so two-sided scanning is **manual duplex**: scan fronts, prompt "flip the stack", scan backs, then interleave. Native duplex is used only if the printer reports `AdfDuplex`.
- Back-page order is a setting (reverse or same order), with a one-time calibration and a swap button in the preview. Warn if the front and back counts differ.
- Presets (Document, Photo, Receipt) hold default options. Open question: remember last-used options per preset (recommended) or use fixed presets.
- The 600 dpi option shows a speed warning on the Pi 3B+.

## Storage and privacy

- Scans are saved automatically to a **Recent** list and kept for **48 hours**. Retention (24, 48 or 72 hours) and a size limit (default 2 GB, oldest removed first) are settings.
- Recent scans are opened with a **PIN**. The screen locks when the user leaves it. Lock out for 5 minutes after 5 wrong tries.
- The person who just scanned can email or share their own result without the PIN.
- Optional: encrypt the scan folder with a key derived from the PIN. This protects against someone taking the card, at the cost of a PIN prompt after each reboot.
- **Nothing is downloaded to the tablet.** The tablet only shows previews. Serve previews with `Cache-Control: no-store`, no service worker, and run the tablet in a kiosk browser with downloads blocked.
- Scans leave the Pi by email (sent from the Pi over SMTP) or by a one-time phone QR link (expires after 5 minutes, works once).
- Print uploads are deleted as soon as printing finishes. There is no printing from files stored on the Pi.

## Printing

- Tapping **Print** shows a QR code. A phone scans it, opens an upload page served by the Pi, and picks a PDF or image. The link carries the print options, works for one upload and expires after 5 minutes.
- The phone and Pi must be on the same LAN (no client isolation). Encode the Pi's IP address in the QR as a fallback for `printhub.local` (mDNS).
- Open question: keep or remove "Choose a file on this tablet instead".
- Office documents are not supported (LibreOffice is too heavy on the Pi 3B+).

## UI

- Home has three tiles: Scan (full width), Copy, Print.
- The separate "Scan to email" tile was removed. Emailing is a button on the scan result.
- Open idea: favourite recipients as one-tap email buttons.
- Other screens: Recent (PIN-locked), Ink (levels and maintenance), Setup (connection, SMTP, retention, PIN).
- Touch targets are 48 to 56 px or larger. Layout is a left rail on tablets and a bottom tab bar on phones. It follows the system light or dark theme.

## Out of scope

- Custom printer firmware: signed, undocumented and risky, and it adds nothing to these goals.
- Multi-printer support is planned: auto-discover devices through CUPS and `ipp-usb`, and show only the features each device reports. Non-IPP-USB printers need manual driver installs.
