# Hardware checklist

First-run checks for a real printer. Do these in order on the Raspberry Pi, after the installer has finished on a fresh system (see `installer/install.sh`). Each step says what to record, so the README status table can be updated with real results.

Nothing here has been run yet. Record the result of each step, including failures.

## 0. Before plugging in

- [ ] Printer Wi-Fi, Ethernet and automatic updates are off, from the printer's own screen (README decision 1).
- [ ] Printer is connected to the Pi by USB only.
- [ ] `printos.service` is running and `/api/status` shows the simulated printer (`PRINTOS_PRINTER=simulated`).

## 1. Printer is seen over USB (README assumption 1)

```bash
lsusb -v -d 03f0: 2>/dev/null | grep -E "bInterfaceClass|bInterfaceProtocol"
```

- [ ] An interface with class 7 and protocol 4 (IPP-USB) is listed. Record the printer model from `lsusb`.

## 2. ipp-usb answers on localhost

```bash
systemctl status ipp-usb --no-pager
curl -sS http://localhost:60000/eSCL/ScannerCapabilities | grep -o 'AdfDuplex' | head -1
curl -sS -o /dev/null -w '%{http_code}\n' http://localhost:60000/ipp/print
```

- [ ] `ipp-usb` is active.
- [ ] The eSCL capabilities list `AdfDuplex` if the printer has a duplex feeder. Record yes or no.
- [ ] The IPP URL returns a response (any HTTP code from the IPP endpoint, not connection refused).

## 3. Create the CUPS queue

PrintOS prints through the queue named in `PRINTOS_CUPS_QUEUE` (default `PrintOS`). It is not created by the installer, because it needs the printer.

```bash
sudo lpadmin -p PrintOS -E -v ipp://localhost:60000/ipp/print -m everywhere
lpstat -p PrintOS
```

- [ ] `lpstat` reports the queue as idle, not disabled or stopped.
- [ ] Print the CUPS test page from the queue (`lp -d PrintOS /usr/share/cups/data/testprint`). Record whether paper came out.

## 4. Switch PrintOS from simulated to the real printer

Edit `/etc/printos/printos.env` and set:

```
PRINTOS_PRINTER=ipp-usb
PRINTOS_CUPS_QUEUE=PrintOS
```

Then restart the service:

```bash
sudo systemctl restart printos
curl -fsS http://127.0.0.1:8080/api/status
```

- [ ] `/api/status` shows the printer as ready, with its real name.
- [ ] Ink levels and feeder state are shown only where the printer reports them. Note any that are missing.

## 5. Scan

- [ ] Scan one page from the glass. A preview appears on the tablet within a few seconds.
- [ ] Load the feeder and scan. Feeder state changes on the Status page when empty and loaded.
- [ ] If the feeder is duplex, scan with two-sided on. Record whether the back pages are captured (README decision 5 and assumption 3).

## 6. Copy

Copy prints paper. Use a single page.

- [ ] Copy one page. The copy comes out and the Recent list does not keep the scan (`waiting_scans` is 0 afterwards).

## 7. Print from the tablet

- [ ] Print a one-page PDF or image through the Print page's QR code. The phone uploads, and the job prints once.

## 8. Discovery from other devices (README assumption 4)

For each device, check whether the printer appears in its normal print dialog without installing software:

- [ ] iPhone or iPad (AirPrint)
- [ ] Mac (AirPrint)
- [ ] Android (Mopria)
- [ ] Windows (IPP Everywhere)
- [ ] Scanning from a phone or Mac (eSCL). Windows scanning is expected to be the least certain.

Note: discovery is not configured by the installer yet (CUPS sharing and AirSane are still to do). A "not found" result here is an expected finding, not a failed check.

## 9. Printer subscription (README assumption 2)

- [ ] Printing and scanning work with the printer's cloud services off. If the printer asks for an HP account or Instant Ink activation, record it here.

## Recording results

After the checks, update the status table in `README.md` with what was tested on the real printer and what was not. Do not mark a row as working if its check was skipped.
