# PrintOS

A self-hosted print and scan server with a touch-friendly web UI, for a USB-connected printer. It runs on a Raspberry Pi and is used from a cheap tablet or any phone or computer on the network.

It exists to replace vendor apps (first target: HP Smart with an HP Smart Tank 7600 series) that reset at random, demand sign-in and terms, and need the printer on the internet. PrintOS talks to the printer over USB with open standards. No cloud account is involved.

## Status

**Built with a simulated printer, not yet tested on hardware.** What exists today:

| Piece | State |
|---|---|
| Clickable UI mock (`mock/index.html`) | Done. Fake data, no backend. The production UI in `frontend/` was built from it |
| Design decisions (`docs/design-decisions.md`) | Done, with open questions listed |
| Storage server (`server/`) | Native install for a Debian LXC (`server/native/`) on Proxmox, the path in use: checks pass and the Pi connects over TLS. The Docker Compose file is kept for other hosts but has never been started |
| Backend | Written, 116 tests pass on a Pi 3B+ against the real PostgreSQL. Printer is simulated, so no real scan or print has been tested |
| Production UI (`frontend/`) | Served by the test Pi. Browser checks: home, Status, Print and Scan pages render; a simulated feeder scan produced 2 page previews; a simulated copy ran (server log: "Copied 2 pages"). Setup page renders (storage connected, email and AirScan shown as not set up). PIN: unlock and change work through the API, and Recent opens in the browser with the test PIN. Not checked: delete (not clicked, it is permanent), email, phone QR, two-sided. Simulated printer only |
| Installer (`installer/install.sh`) | Run on the test Pi: service installed, enabled, answering, and advertised over mDNS as printos.local (not checked from another device). Printer queue and printer discovery not set up |
| Boot partition (`bootfs/`) | Notes and SSH enable file only. Not tested on a fresh SD card |
| Testing against a real printer | In progress (HP Smart Tank 7600, 06 Dec 2026). Verified: USB and IPP-USB seen, eSCL responds (single-sided feeder, no `AdfDuplex`), CUPS queue `PrintOS` created, PrintOS switched to `ipp-usb` and reports `ready`, one glass scan (300 dpi colour). Phone QR link verified from a phone (07 Dec 2026, after the port fix in `beba406`). Not yet tested: feeder scan, copy, print, discovery from other devices, email, two-sided. The printer's Wi-Fi is on by choice during stability testing, so it stays usable. It is advertised on the LAN as `OfficePrinter`. Turn Wi-Fi off before relying on the setup (decision 1). Follow [`docs/hardware-checklist.md`](docs/hardware-checklist.md) |

Nothing here has been run against a printer. See [Assumptions to verify](#assumptions-to-verify-on-real-hardware) before building on any of it.

## Try the mock

Open `mock/index.html` in a browser. No build step. The QR codes load a small library from a CDN, so they need internet access (without it, a placeholder shows).

The **Prototype controls** bar at the bottom of every screen flips the printer states the real app would read: paper in the feeder, two-sided scanning support, low ink, printer asleep, and a different printer model.

## Goals

- Print, scan, copy, scan-to-email, and ink levels from one touch screen.
- Work with the printer's internet connection **off**. The printer is connected by USB only.
- Be visible as a normal printer to iPhone, iPad, Mac, Windows and Android through their usual print dialogs.
- Run on a Raspberry Pi 3B+ and be light enough for a cheap tablet. The tablet only runs a web page.
- Keep scans for 48 hours behind a PIN so they can be recovered, stored on **your own home server** (not on the print server's memory card), and keep nothing else.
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
    Q[(Small RAM spool<br/>print uploads +<br/>scans waiting for server)]
    M[SMTP client]
  end
  subgraph Home[Home server container or VM]
    DB[(PostgreSQL<br/>scans, favourites,<br/>settings, PIN hash)]
  end
  PR[Printer<br/>USB only]
  T -- HTTP --> W
  P -- IPP / AirPrint / Mopria --> C
  A -. advertises .-> P
  W --> C
  W -- eSCL scan, IPP status --> I
  C --> I
  I -- USB --> PR
  W -- TLS, LAN only --> DB
  W --> Q
  W --> M
  M -- scans by email --> Internet[(Your mail server)]
```

The print server is the only thing that talks to the printer. Everything else reaches the printer through it. The print server keeps **no durable data**: scans, favourites, settings and the PIN live on the home server.

### Components

| Component | Role |
|---|---|
| Web app and API | Serves the UI, runs scan jobs, reads printer state, manages storage, PIN and email |
| CUPS | Print spooler. Shares the printer to other devices and handles print jobs |
| `ipp-usb` | Exposes the printer's IPP printing and eSCL scanning on localhost over the USB cable, so no vendor driver is needed |
| Avahi | Advertises the printer and scanner on the network (Bonjour/mDNS) |
| Scanner sharing | A SANE-to-eSCL server (for example AirSane) so other devices can scan |
| RAM spool | A small in-memory area for print uploads and for scans waiting to reach the home server. Never written to the SD card |
| Home server (storage) | A container or VM running PostgreSQL. Holds recent scans, favourites, settings and the PIN hash. Enforces the 48-hour expiry |

### Data flow

- **Scan:** the web app asks the printer for a scan over eSCL, assembles the pages, writes them to the home server, and shows a preview. The scan leaves by email or a one-time phone link. If the server is unreachable, the scan waits in the RAM spool and is saved when the server is back.
- **Print from any device:** the device sends the job to the shared CUPS printer. It prints, then the spool file is removed.
- **Print from the tablet UI:** Print shows a QR code. A phone scans it and uploads one file to a single-use link. It prints and the file is deleted. Print files never go to the home server.
- **Status:** ink levels, feeder state, and capabilities are read from the printer on demand.

## Architectural decisions

| # | Decision | Why | Trade-off |
|---|---|---|---|
| 1 | **Printer connected by USB only**, with its Wi-Fi, Ethernet and cloud services off. *Exception during testing:* Wi-Fi is on, by the owner's choice, to keep the printer available for stability testing | Removes the printer's route to the internet and to vendor apps | Firmware updates need a manual "maintenance mode": turn Wi-Fi on from the printer's own screen, update, turn it off. The app cannot read or change these printer settings |
| 2 | **IPP-over-USB (`ipp-usb`)** as the printer transport | Open standard. Gives driverless IPP printing and eSCL scanning with no vendor software | Needs the printer to support it. Fallback is HPLIP with the SANE `hpaio` backend, which is clunkier and may block scanning during a print |
| 3 | **Scanner behind an interface** | The eSCL and SANE paths can both be supported without rewriting the app | A little extra code |
| 4 | **Capability-driven UI** | Options appear only if the printer reports them (feeder, two-sided scan, colour, paper sizes, maintenance). Unreported values are hidden, never guessed | Some printers show fewer controls |
| 5 | **Manual duplex scanning** | The 7600's feeder is single-sided. The app scans fronts, prompts to flip the stack, scans backs, then interleaves them | Slower than a one-pass duplex scanner. Back-page order needs a setting and a preview |
| 6 | **48-hour rolling storage behind a PIN** | Scans can be recovered, but nothing lingers. Retention (24, 48 or 72 hours) and a size limit are settings, enforced on the server | The PIN guards the web screen only. Disk encryption was ruled out: both machines sit in a private home or office |
| 7 | **Data lives on a home server, not on the print server** | Removes SD card wear and keeps the data on a machine that is backed up. The print server becomes replaceable: swap the Pi, point it at the server, and nothing is lost | Scanning now depends on a second machine being reachable on the LAN (see decision 17) |
| 8 | **Nothing is downloaded to the tablet** | The tablet shows previews only. Scans leave by email or a one-time phone QR link | Needs `Cache-Control: no-store`, no service worker, and a kiosk browser with downloads blocked |
| 9 | **No printing from stored files** | Uploaded files are deleted as soon as they have printed | No reprint without re-sending the file |
| 10 | **QR upload for printing from the tablet UI** | The system keeps no files to print from. A phone uploads to a single-use, 5-minute link | Phone and system must be on the same network (no client isolation) |
| 11 | **Standard discovery for other devices** | AirPrint/Bonjour for Apple, Mopria/IPP Everywhere for Android and Windows, eSCL for scanning | Windows discovery and Windows scanning are the least certain parts |
| 12 | **Scan-to-email is sent from the system over SMTP** | No cloud service. Favourite recipients are one-tap chips | Needs outbound internet from the system, even though the printer has none |
| 13 | **Web UI, not a native app** | One codebase for tablet, phone and desktop. No app store. Light enough for a cheap tablet | No offline use |
| 14 | **Vendor-neutral naming in the UI** | The UI says "PrintOS", "this system" and "the printer". It never mentions the Pi or other internals | The README and docs carry the technical detail instead |
| 15 | **No custom printer firmware** | Printer firmware is signed and undocumented, and it adds nothing to these goals | None |
| 16 | **PostgreSQL as the only server component** | One container holds metadata and the scan pages (as `bytea`, so deleting a scan deletes its pages), so there is one thing to run, secure and back up. Volume is small: 48 hours of scans | Not the cleanest long-term design for big files. An object store such as MinIO can be added later behind the same interface |
| 17 | **Graceful when the server is down** | Printing, discovery and copy do not need the server. New scans wait in a capped RAM spool and are flushed when it returns. The UI shows a banner and Recent is unavailable | A reboot of the print server while the server is down loses the spooled scans |
| 18 | **Config on the server, cached on the print server** | Favourites, presets and settings survive replacing the Pi. A read-only local copy keeps the UI usable if the server is down | Two copies to keep consistent. The server wins |
| 19 | **Database access is narrow** | The print server connects with a dedicated, minimum-privilege role over TLS, and the server's firewall only accepts that machine. The tablet never contacts the server: previews and downloads go through the print server | Credentials for that role live on the print server |
| 20 | **Expiry enforced on the server** | A scheduled job on the home server deletes expired scans, and reads also filter on expiry, so expired scans are never served even if the job is late | Needs `pg_cron` or an equivalent scheduler in the container |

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
| Network name | The system |
| Storage used, recent scans | The home server |

Not readable from outside, so not shown: whether the printer's Wi-Fi or automatic updates are off, and whether vendor cloud services are on. Setup includes a reminder instead.

## Assumptions to verify on real hardware

These decide whether the design works. Check them before writing the backend.

1. **The printer exposes IPP-over-USB and eSCL.** Verified on the Smart Tank 7600: IPP-USB interface present, eSCL `ScannerCapabilities` answers with an ADF and colour modes, no duplex feeder.
   ```
   lsusb -v -d 03f0: 2>/dev/null | grep -E "bInterfaceClass|bInterfaceProtocol"   # class 7, protocol 4 = IPP-USB
   sudo apt install ipp-usb
   curl http://localhost:60000/eSCL/ScannerCapabilities                          # look for AdfDuplex
   ```
2. **The printer is not locked to a vendor subscription.** HP+ or Instant Ink activation may require the cloud.
3. **Feeder and duplex behaviour** matches the capabilities the printer reports.
4. **Discovery works** from iPhone, Mac, Android and Windows. Windows scanning over WSD has no mature Linux server and may be unsupported.
5. **Home server:** a PostgreSQL container or VM is reachable from the Pi over TLS, and a 10-page 300 dpi colour scan uploads in a few seconds on your LAN.
6. **Performance:** a Pi 3B+ has 1 GB of RAM. 600 dpi colour, OCR and Office document printing are slow or unsuitable there. Heavy features stay optional and off by default.

## Hardware and OS

| Item | Choice |
|---|---|
| Computer | Raspberry Pi 3B+ (a Pi 4 or 5 if you want OCR or 600 dpi workflows) |
| OS | Raspberry Pi OS Lite (64-bit) or DietPi. Both are Debian-based. The installer should be Debian-generic |
| Storage | A decent SD card for the OS only. Scan data lives on the home server |
| Home server | A container or VM with PostgreSQL 16 or later and a volume with a few GB free, backed up with your other services |
| Access | Headless over SSH. Key-based login is recommended, including for root |

## Repository layout

Current files:

```
PrintHub/
├── README.md                  This file
├── .gitignore                 Keeps server secrets (.env, certs) out of git
├── .gitattributes             Unix line endings, so the scripts run on Linux
├── backend/                   Web app and API: scan, print, copy, share links, status, storage, PIN, email
│   ├── printos/               The application package (run with `python -m printos`)
│   │   └── printer/           Printer adapters: simulated, ipp-usb (IPP, eSCL, CUPS)
│   ├── tests/                 pytest suite. Database tests run only with `-m db` and a real PostgreSQL
│   └── requirements*.txt      Runtime and test dependencies
├── frontend/                  The production tablet UI (index.html and app.js, no build step)
├── installer/
│   ├── install.sh             Idempotent installer for the Pi: packages, app, venv, service, mDNS
│   ├── printos.env.example    Template for /etc/printos/printos.env (the database password goes there, not in git)
│   └── printos-avahi.service  Avahi advertisement for printos.local
├── bootfs/                    Notes and an empty `ssh` file for the SD card's boot partition (not yet tested on a fresh card)
├── docs/
│   ├── design-decisions.md    Detailed decisions, open questions, discovery matrix
│   └── hardware-checklist.md  First-run checks for a real printer, in order
├── mock/
│   └── index.html             Clickable UI prototype (single file, no build)
└── server/                    Home server side (see server/README.md)
    ├── README.md              Setup, lock-down, backups, what was and was not tested
    ├── docker-compose.yml     PostgreSQL container (TLS) and the expiry job. Not used on the Proxmox setup; never started
    ├── schema.sql             Tables, triggers, row-level security, privileges, purge function
    ├── pg_hba.conf            Who may connect: TLS only, from the print server
    ├── gen-certs.sh           Self-signed TLS certificate for the server
    ├── .env.example           Template for the three database passwords
    ├── native/                Install without Docker on a Debian 12 LXC or VM
    │   ├── install.sh         PostgreSQL 16, TLS, access rules, roles, schema, expiry timer
    │   ├── check.sh           Checks roles, TLS-only access, row-level security and expiry
    │   └── pg_hba.conf        Access rules for the native install
    └── initdb/
        └── 01-roles.sh        Creates the print server and janitor roles on first start
```

## Roadmap

1. Done: backend with a simulated printer, 116 tests passing on the Pi against the real PostgreSQL.
2. Done: production UI wired to the backend and served by the Pi.
3. Done: installer, tested from a clean state on the test Pi. The bootfs bundle is written but not yet tested on a fresh SD card.
4. To do, needs the printer: connect it and work through [`docs/hardware-checklist.md`](docs/hardware-checklist.md). This checks the assumptions above on the real printer and the home server.
5. To do: create the CUPS queue, configure printer discovery (CUPS sharing, AirSane), then test discovery on each platform.
6. To do in the UI: browser checks not yet run for delete, email and two-sided copy. Phone QR is verified from a phone.

## Open questions

- Should presets remember last-used options per preset, or stay fixed?
- Keep or remove "Choose a file on this tablet instead" on the print QR screen?
- Allow an optional longer PIN than four digits?
- Support more than one printer at once?
- Keep scan files inside PostgreSQL, or add an object store (MinIO) now?
- Where does the PIN hash live: on the home server (shared by all print servers) or per print server?

## License

None chosen yet.
