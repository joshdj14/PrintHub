# PrintOS design decisions

PrintOS is a print and scan server for a USB-connected printer (first target: HP Smart Tank 7600 series), running on a Raspberry Pi 3B+, with a touch-friendly web UI for a cheap tablet. The goal is to replace HP Smart: no sign-in, no terms, no cloud, no random resets.

`mock/index.html` is a clickable prototype of the UI with fake data. Open it in a browser. The "Prototype controls" bar at the bottom of each screen simulates printer states, including a different printer model.

The UI never mentions the Pi or other implementation details. It says "PrintOS", "this system" or "the printer".

## Connection

- The printer is connected to the system by **USB only**.
- Printer Wi-Fi, Ethernet, HP Smart, Web Services/ePrint and firmware auto-update are turned off.
- For firmware updates ("maintenance mode"), turn the printer's Wi-Fi on from its own touchscreen, update, then turn it off again.
- Transport is IPP-over-USB through the `ipp-usb` daemon, which exposes IPP printing and eSCL scanning on localhost. CUPS and the app both use it.
- Fallback if the printer does not expose IPP-USB: HPLIP with the SANE `hpaio` backend. Keep the scanner behind an interface so either path works.
- The printer name shown in the UI is read from the connected printer, not hard-coded. The home screen shows "PrintOS connected to: <Wi-Fi name>" under it.
- Risk to check first: if the printer was activated with HP+, it may require the cloud.

Checks to run before building:

```
lsusb -v -d 03f0: 2>/dev/null | grep -E "bInterfaceClass|bInterfaceProtocol"   # class 7, protocol 4 = IPP-USB
sudo apt install ipp-usb
curl http://localhost:60000/eSCL/ScannerCapabilities                          # look for AdfDuplex
```

## Discoverable by other devices

Goal: phones, tablets and computers see the system as a normal printer, and as a scanner where the platform supports it.

| Platform | Mechanism | How it is provided |
|---|---|---|
| iPhone, iPad, Mac | AirPrint over Bonjour (mDNS `_ipp._tcp` with `_universal` subtype) | CUPS shared printer plus Avahi |
| Android | Mopria and IPP Everywhere | Same CUPS and Avahi advertisement |
| Windows | IPP Everywhere (Add printer, then pick it from the list) and WSD discovery | CUPS, plus a WS-Discovery daemon for the Windows network list |
| Scanning from Mac, iPhone, Android | eSCL (AirScan, `_uscan._tcp`) | A SANE-to-eSCL server such as AirSane, or a proxy of the printer's own eSCL |
| Scanning from Windows | WSD scan | No mature Linux server. Needs testing, may be unsupported. |

- The name shown on other devices is a setting (default "PrintOS Office").
- Printing from those devices is spooled, printed and the file deleted, consistent with the no-stored-files rule.
- Windows discovery and Windows scanning are the least certain parts and need testing on real machines.

## What is read live and what is not

Everything the UI shows should be read from the printer or the system. If the printer does not report a value, the row is hidden, never guessed.

| Shown in the UI | Source | Notes |
|---|---|---|
| Printer name, supplies type, colour, two-sided, paper sizes | IPP printer attributes | Reliable |
| Status (ready, sleeping) | IPP `printer-state` and reasons | Sleep state can be patchy over USB |
| Firmware version | IPP firmware attribute | Only if the printer reports it, otherwise hidden |
| Ink or toner levels and colours | IPP `marker-*` attributes | Estimates on tank printers |
| Glass, feeder, two-sided scan, resolutions | eSCL `ScannerCapabilities` | Needs eSCL |
| Feeder loaded or empty | eSCL `ScannerStatus` | Loaded or empty only, never a sheet count |
| Print queue | CUPS | |
| Network name, storage used and free, USB drive | The system | |
| Maintenance actions (clean, align, test page) | Printer-specific commands | May not exist over USB. Hidden when unsupported |

Not readable from outside, so not shown: whether the printer's Wi-Fi is off, whether its automatic updates are off, and whether HP cloud services are enabled. Setup includes a reminder to keep them off instead.

## Hardware and OS

- Raspberry Pi 3B+ is enough for print, scan and email at 150 to 300 dpi.
- OCR, 600 dpi colour assembly and Office printing are slow or unsuitable on 1 GB of RAM. Upgrade to a Pi 4 or 5 if those matter. Keep heavy features optional and off by default.
- OS: Raspberry Pi OS Lite (64-bit) or DietPi. Both are Debian-based. The setup script should be Debian-generic.
- The Pi sits in an office that nobody else touches, so disk encryption is not required.

## Scanning

- Source is Auto by default: feeder if paper is loaded (eSCL `ScannerAdfLoaded`), otherwise glass. Feeder and glass can also be chosen.
- The ADF is single-sided, so two-sided scanning is **manual duplex**: scan fronts, prompt "flip the stack", scan backs, then interleave. Native duplex is used only if the printer reports `AdfDuplex`.
- Back-page order is a setting (reverse or same order), with a one-time calibration and a swap button in the preview. Warn if the front and back counts differ.
- Presets (Document, Photo, Receipt) hold default options. Open question: remember last-used options per preset (recommended) or use fixed presets.
- The 600 dpi option shows a speed warning.

## Storage and privacy

- Scans are saved automatically to a **Recent** list and kept for **48 hours**. Retention (24, 48 or 72 hours) and a size limit (default 2 GB, oldest removed first) are settings.
- **Storage location is a setting.** It is a drive picker (internal storage or a detected USB drive) plus a folder path, and it covers recent scans and all temporary files such as uploads waiting to print. Moving it to a USB drive avoids wearing out the SD card. Existing scans are moved when it changes.
- Recent scans are opened with a **PIN**. The screen locks when the user leaves it. Lock out for 5 minutes after 5 wrong tries.
- The person who just scanned can email or share their own result without the PIN.
- **Nothing is downloaded to the tablet.** The tablet only shows previews. Serve previews with `Cache-Control: no-store`, no service worker, and run the tablet in a kiosk browser with downloads blocked.
- Scans leave the system by email (sent over SMTP) or by a one-time phone QR link (expires after 5 minutes, works once).
- Print uploads are deleted as soon as printing finishes. There is no printing from files stored on the system.

## Email

- Favourite recipients are managed in Setup (name and address, add and remove).
- In the email dialog they appear as one-tap chips. Tapping a chip adds or removes that address in the To field, so several can be selected. Typing a new address offers "Save as favourite".

## Printing

- The normal way to print is from any device's own print dialog, choosing the system's name (see "Discoverable by other devices").
- On the tablet UI, **Print** shows a QR code. A phone scans it, opens an upload page, and picks a PDF or image. The link carries the print options, works for one upload and expires after 5 minutes. The phone must be on the same network (no client isolation).
- The **print queue** is always visible on the Print screen and on Home, with a Cancel button on pending jobs.
- Open question: keep or remove "Choose a file on this tablet instead".
- Office documents are not supported (LibreOffice is too heavy on the Pi 3B+).

## UI

- Home has three tiles: Scan (full width), Copy, Print. Beside them: status, print queue, ink summary and recent activity.
- Emailing is a button on the scan result, not a separate tile.
- Other screens: Recent (PIN-locked), Ink (levels and maintenance), Setup (connection, email, favourites, storage, other devices).
- Touch targets are 48 to 56 px or larger. Layout is a left rail on tablets and a bottom tab bar on phones. It follows the system light or dark theme.

## Out of scope

- Custom printer firmware: signed, undocumented and risky, and it adds nothing to these goals.
- Multi-printer support is planned: auto-discover devices through CUPS and `ipp-usb`, and show only the features each device reports. Non-IPP-USB printers need manual driver installs.
