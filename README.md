# PrintOS

A self-hosted print and scan server with a touch-friendly web UI, for a USB-connected printer. It runs on a Raspberry Pi and is used from a cheap tablet or any phone or computer on the network.

It exists to replace vendor apps (first target: HP Smart with an HP Smart Tank 7600 series) that reset at random, demand sign-in and terms, and need the printer on the internet. PrintOS talks to the printer over USB with open standards. No cloud account is involved.

## Status

**Design stage.** What exists today:

| Piece | State |
|---|---|
| Clickable UI mock (`mock/index.html`) | Done. Fake data, no backend |
| Design decisions (`docs/design-decisions.md`) | Done, with open questions listed |
| Backend, installer, first-boot bundle | Not started |
| Testing against a real printer | Not started. Several assumptions below must be verified on hardware first |

Nothing here has been run against a printer. See [Assumptions to verify](#assumptions-to-verify-on-real-hardware) before building on any of it.

## Try the mock

Open `mock/index.html` in a browser. No build step. The QR codes load a small library from a CDN, so they need internet access (without it, a placeholder shows).

The **Prototype controls** bar at the bottom of every screen flips the printer states the real app would read: paper in the feeder, two-sided scanning support, low ink, printer asleep, and a different printer model.

## Goals

- Print, scan, copy, scan-to-email, and ink levels from one touch screen.
- Work with the printer's internet connection **off**. The printer is connected by USB only.
- Be visible as a normal printer to iPhone, iPad, Mac, Windows and Android through their usual print dialogs.
- Run on a Raspberry Pi 3B+ and be light enough for a cheap tablet. The tablet only runs a web page.
- Keep scans for 48 hours behind a PIN so they can be recovered, and keep nothing else.
- Show only what the connected printer actually reports.

## Architecture

```mermaid
flowchart LR
  subgraph Clients
    T[Tablet<br/>PrintOS web UI]
    P[Phone / Mac / Windows / Android<br/>normal print dialog]
  end
  subgraph System[Raspberry Pi]
    W[Web app + API]
    C[CUPS<br/>shared printer]
    A[Avahi / Bonjour<br/>discovery]
    I[ipp-usb<br/>IPP + eSCL on localhost]
    S[(Storage<br/>48 h recent scans<br/>+ temp files)]
    M[SMTP client]
  end
  PR[Printer<br/>USB only]
  T -- HTTP --> W
  P -- IPP / AirPrint / Mopria --> C
  A -. advertises .-> P
  W --> C
  W -- eSCL scan, IPP status --> I
  C --> I
  I -- USB --> PR
  W --> S
  W --> M
  M -- scans by email --> Internet[(Your mail server)]
```

The system is the only thing that talks to the printer. Everything else reaches the printer through it.

### Components

| Component | Role |
|---|---|
| Web app and API | Serves the UI, runs scan jobs, reads printer state, manages storage, PIN and email |
| CUPS | Print spooler. Shares the printer to other devices and handles print jobs |
| `ipp-usb` | Exposes the printer's IPP printing and eSCL scanning on localhost over the USB cable, so no vendor driver is needed |
| Avahi | Advertises the printer and scanner on the network (Bonjour/mDNS) |
| Scanner sharing | A SANE-to-eSCL server (for example AirSane) so other devices can scan |
| Storage | A folder (internal or a USB drive) holding recent scans and temporary uploads |

### Data flow

- **Scan:** the web app asks the printer for a scan over eSCL, assembles the pages, saves them to Recent, and shows a preview. The scan leaves by email or a one-time phone link.
- **Print from any device:** the device sends the job to the shared CUPS printer. It prints, then the spool file is removed.
- **Print from the tablet UI:** Print shows a QR code. A phone scans it and uploads one file to a single-use link. It prints and the file is deleted.
- **Status:** ink levels, feeder state, and capabilities are read from the printer on demand.

## Architectural decisions

| # | Decision | Why | Trade-off |
|---|---|---|---|
| 1 | **Printer connected by USB only**, with its Wi-Fi, Ethernet and cloud services off | Removes the printer's route to the internet and to vendor apps | Firmware updates need a manual "maintenance mode": turn Wi-Fi on from the printer's own screen, update, turn it off. The app cannot read or change these printer settings |
| 2 | **IPP-over-USB (`ipp-usb`)** as the printer transport | Open standard. Gives driverless IPP printing and eSCL scanning with no vendor software | Needs the printer to support it. Fallback is HPLIP with the SANE `hpaio` backend, which is clunkier and may block scanning during a print |
| 3 | **Scanner behind an interface** | The eSCL and SANE paths can both be supported without rewriting the app | A little extra code |
| 4 | **Capability-driven UI** | Options appear only if the printer reports them (feeder, two-sided scan, colour, paper sizes, maintenance). Unreported values are hidden, never guessed | Some printers show fewer controls |
| 5 | **Manual duplex scanning** | The 7600's feeder is single-sided. The app scans fronts, prompts to flip the stack, scans backs, then interleaves them | Slower than a one-pass duplex scanner. Back-page order needs a setting and a preview |
| 6 | **48-hour rolling storage behind a PIN** | Scans can be recovered, but nothing lingers. Retention (24, 48 or 72 hours) and a size limit are settings | The PIN guards the web screen only. Disk encryption was ruled out: the system sits in a private office |
| 7 | **Storage location is configurable** | A USB drive avoids SD card wear. Covers recent scans and all temporary files | Moving it means moving existing scans |
| 8 | **Nothing is downloaded to the tablet** | The tablet shows previews only. Scans leave by email or a one-time phone QR link | Needs `Cache-Control: no-store`, no service worker, and a kiosk browser with downloads blocked |
| 9 | **No printing from stored files** | Uploaded files are deleted as soon as they have printed | No reprint without re-sending the file |
| 10 | **QR upload for printing from the tablet UI** | The system keeps no files to print from. A phone uploads to a single-use, 5-minute link | Phone and system must be on the same network (no client isolation) |
| 11 | **Standard discovery for other devices** | AirPrint/Bonjour for Apple, Mopria/IPP Everywhere for Android and Windows, eSCL for scanning | Windows discovery and Windows scanning are the least certain parts |
| 12 | **Scan-to-email is sent from the system over SMTP** | No cloud service. Favourite recipients are one-tap chips | Needs outbound internet from the system, even though the printer has none |
| 13 | **Web UI, not a native app** | One codebase for tablet, phone and desktop. No app store. Light enough for a cheap tablet | No offline use |
| 14 | **Vendor-neutral naming in the UI** | The UI says "PrintOS", "this system" and "the printer". It never mentions the Pi or other internals | The README and docs carry the technical detail instead |
| 15 | **No custom printer firmware** | Printer firmware is signed and undocumented, and it adds nothing to these goals | None |

More detail, including open questions, is in [`docs/design-decisions.md`](docs/design-decisions.md).

## What is read live

| Shown in the UI | Source |
|---|---|
| Printer name, supplies type, colour, two-sided, paper sizes | IPP printer attributes |
| Ink or toner levels and colours | IPP `marker-*` attributes (estimates on tank printers) |
| Glass, feeder, two-sided scan, resolutions | eSCL `ScannerCapabilities` |
| Feeder loaded or empty | eSCL `ScannerStatus` (never a sheet count) |
| Firmware version | IPP, only if the printer reports it |
| Print queue | CUPS |
| Network name, storage used, USB drive | The system |

Not readable from outside, so not shown: whether the printer's Wi-Fi or automatic updates are off, and whether vendor cloud services are on. Setup includes a reminder instead.

## Assumptions to verify on real hardware

These decide whether the design works. Check them before writing the backend.

1. **The printer exposes IPP-over-USB and eSCL.**
   ```
   lsusb -v -d 03f0: 2>/dev/null | grep -E "bInterfaceClass|bInterfaceProtocol"   # class 7, protocol 4 = IPP-USB
   sudo apt install ipp-usb
   curl http://localhost:60000/eSCL/ScannerCapabilities                          # look for AdfDuplex
   ```
2. **The printer is not locked to a vendor subscription.** HP+ or Instant Ink activation may require the cloud.
3. **Feeder and duplex behaviour** matches the capabilities the printer reports.
4. **Discovery works** from iPhone, Mac, Android and Windows. Windows scanning over WSD has no mature Linux server and may be unsupported.
5. **Performance:** a Pi 3B+ has 1 GB of RAM. 600 dpi colour, OCR and Office document printing are slow or unsuitable there. Heavy features stay optional and off by default.

## Hardware and OS

| Item | Choice |
|---|---|
| Computer | Raspberry Pi 3B+ (a Pi 4 or 5 if you want OCR or 600 dpi workflows) |
| OS | Raspberry Pi OS Lite (64-bit) or DietPi. Both are Debian-based. The installer should be Debian-generic |
| Storage | A decent SD card, or better a small USB SSD, for the recent-scans folder |
| Access | Headless over SSH. Key-based login is recommended, including for root |

## Repository layout

Current files:

```
PrintHub/
├── README.md                  This file
├── docs/
│   └── design-decisions.md    Detailed decisions, open questions, discovery matrix
└── mock/
    └── index.html             Clickable UI prototype (single file, no build)
```

Planned, not yet created:

```
PrintHub/
├── backend/                   Web app and API: scan, print, status, storage, PIN, email
├── frontend/                  The production UI, built from the mock
├── installer/
│   └── install.sh             Installs CUPS, ipp-usb, Avahi, scanner sharing, the app and its service
├── bootfs/                    Files to copy onto the SD card's boot partition (SSH, first-run setup)
└── docs/
    └── hardware-checklist.md  First-run checks for a real printer
```

## Roadmap

1. Verify the assumptions above on the real printer.
2. Backend with a simulated printer so it runs without hardware, then a real USB adapter.
3. Wire the mock UI to the backend.
4. Installer and bootfs bundle for a headless first boot.
5. Discovery from other devices, then hardware test on each platform.

## Open questions

- Should presets remember last-used options per preset, or stay fixed?
- Keep or remove "Choose a file on this tablet instead" on the print QR screen?
- Allow an optional longer PIN than four digits?
- Support more than one printer at once?

## License

None chosen yet.
