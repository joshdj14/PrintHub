#!/usr/bin/env bash
# Installs PrintOS on a Debian-based print server (Raspberry Pi OS or DietPi).
#
# Run from a checkout, as root:
#   sudo bash installer/install.sh
#
# Before the first run, create /etc/printos/printos.env from installer/printos.env.example
# (database password included). Run it again after changes; it is safe to repeat.
#
# Not done here, because it needs the printer: creating the CUPS queue "PrintOS"
# (see the TODO at the end) and checking eSCL/IPP on real hardware.
set -euo pipefail
export LANG=C.UTF-8 LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root: sudo bash installer/install.sh" >&2
  exit 1
fi

REPO="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/printos
ENV_FILE=/etc/printos/printos.env
SVC_USER=printos-web
PORT=8080

say() { printf '\n== %s\n' "$*"; }

say "Operating system packages"
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip curl cups cups-client avahi-daemon ipp-usb

say "Service user"
if ! id "$SVC_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$APP" --shell /usr/sbin/nologin "$SVC_USER"
fi

say "Settings"
if [ ! -f "$ENV_FILE" ]; then
  echo "$ENV_FILE does not exist." >&2
  echo "Copy installer/printos.env.example there, replace CHANGE_ME, then run this again." >&2
  exit 1
fi
if grep -q 'CHANGE_ME' "$ENV_FILE"; then
  echo "$ENV_FILE still contains CHANGE_ME. Fill in the database password first." >&2
  exit 1
fi
chown root:"$SVC_USER" "$ENV_FILE"
chmod 0640 "$ENV_FILE"

say "Application files"
install -d -m 0755 "$APP" "$APP/backend"
rm -rf "$APP/backend/printos" "$APP/frontend"
cp -a "$REPO/backend/printos" "$APP/backend/"
cp -a "$REPO/backend/requirements.txt" "$APP/backend/"
cp -a "$REPO/frontend" "$APP/frontend"
find "$APP" -name __pycache__ -type d -prune -exec rm -rf {} +

say "Python environment"
if [ ! -x "$APP/venv/bin/python" ]; then
  python3 -m venv "$APP/venv"
fi
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r "$APP/backend/requirements.txt"

say "Service"
cat > /etc/systemd/system/printos.service <<UNIT
[Unit]
Description=PrintOS print and scan server
After=network-online.target cups.service
Wants=network-online.target

[Service]
User=$SVC_USER
Group=$SVC_USER
EnvironmentFile=$ENV_FILE
Environment=PRINTOS_STATIC_DIR=$APP/frontend PRINTOS_HOST=0.0.0.0 PRINTOS_PORT=$PORT
WorkingDirectory=$APP/backend
ExecStart=$APP/venv/bin/python -m printos
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
UNIT
install -m 0644 "$REPO/installer/printos-avahi.service" /etc/avahi/services/printos.service
systemctl daemon-reload
systemctl enable --now cups avahi-daemon
systemctl reload avahi-daemon || true
systemctl enable ipp-usb
systemctl enable printos.service
systemctl restart printos.service

say "Health check"
ok=0
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    ok=1
    break
  fi
  sleep 1
done
if [ "$ok" -ne 1 ]; then
  echo "The service did not answer on port $PORT. Recent log:" >&2
  journalctl -u printos.service -n 40 --no-pager >&2 || true
  exit 1
fi
echo "PrintOS answers on port $PORT."

say "Done. Still to do when the printer is connected"
echo "- Create the CUPS queue named in PRINTOS_CUPS_QUEUE (default PrintOS) with lpadmin."
echo "- Check eSCL and IPP on the printer (see README, assumptions 1 and 3)."
echo "- Printer discovery (CUPS sharing, AirScan/AirSane) is not configured. PrintOS itself is advertised as printos.local via mDNS."
