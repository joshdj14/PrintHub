#!/bin/bash
# Installs the PrintOS storage server without Docker: PostgreSQL 16 and the expiry job
# (a systemd timer). For a Debian 12 container or VM, for example a Proxmox LXC.
#
# Run as root from a clone of the repository, giving the address the print server
# connects from:
#
#   ./server/native/install.sh 192.168.0.60/32      # one print server
#   ./server/native/install.sh 192.168.0.0/24       # whole LAN, until you know its address
#
# Safe to run again. It rewrites the config, the access rules and the timer, and keeps the
# certificate, passwords and data. Roles and tables are created only if they are missing.
set -euo pipefail

ALLOW="${1:-}"
if ! [[ "$ALLOW" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$ ]]; then
  echo "Usage: $0 <print-server-address/prefix>, for example 192.168.0.60/32" >&2
  exit 1
fi
[ "$(id -u)" -eq 0 ] || { echo "Run as root." >&2; exit 1; }

PGVER=16
HERE="$(cd "$(dirname "$0")" && pwd)"
SERVER="$(dirname "$HERE")"
ENVFILE="$SERVER/.env"
CONF="/etc/postgresql/$PGVER/main"
CERTDIR=/etc/printos/certs
IP="$(hostname -I | tr ' ' '\n' | grep -E '^[0-9]+(\.[0-9]+){3}$' | head -1)"
NAME="$(hostname)"
[ -n "$IP" ] || { echo "This machine has no IP address." >&2; exit 1; }

export LANG=C.UTF-8 LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive
cd /   # the postgres user cannot read root's home directory

sql() { runuser -u postgres -- psql -X -q -tA -v ON_ERROR_STOP=1 "$@"; }

echo "== Packages (PostgreSQL $PGVER from apt.postgresql.org)"
apt-get update -qq
apt-get install -y -qq postgresql-common ca-certificates openssl >/dev/null
if ! apt-cache show "postgresql-$PGVER" >/dev/null 2>&1; then
  /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y >/dev/null
fi
apt-get install -y -qq "postgresql-$PGVER" "postgresql-client-$PGVER" >/dev/null
[ -d "$CONF" ] || pg_createcluster "$PGVER" main >/dev/null

echo "== Passwords ($ENVFILE)"
gen() { openssl rand -base64 24 | tr -d '/+=\n' | cut -c1-24; }
if [ ! -s "$ENVFILE" ]; then
  ( umask 077; printf 'APP_PASSWORD=%s\nJANITOR_PASSWORD=%s\n' "$(gen)" "$(gen)" > "$ENVFILE" )
  echo "Created with new random passwords."
fi
chmod 600 "$ENVFILE"
APP_PASSWORD="$(sed -n 's/^APP_PASSWORD=//p' "$ENVFILE" | tail -1)"
# The janitor logs in over the local socket without a password. The role still needs one.
JANITOR_PASSWORD="$(sed -n 's/^JANITOR_PASSWORD=//p' "$ENVFILE" | tail -1)"
[ -n "$APP_PASSWORD" ] || { echo "APP_PASSWORD is empty in $ENVFILE." >&2; exit 1; }
[ -n "$JANITOR_PASSWORD" ] || JANITOR_PASSWORD="$(gen)"

echo "== TLS certificate ($CERTDIR)"
if [ -f "$CERTDIR/server.crt" ] && [ -f "$CERTDIR/server.key" ]; then
  echo "Keeping the existing certificate. Delete $CERTDIR to make a new one."
  chown postgres:postgres "$CERTDIR/server.key" "$CERTDIR/server.crt"
else
  install -d -m 755 /etc/printos
  install -d -m 755 "$CERTDIR"
  CERT_DIR="$CERTDIR" CERT_OWNER=postgres:postgres "$SERVER/gen-certs.sh" "$NAME" "$IP"
fi

echo "== Config and access rules"
install -d -o postgres -g postgres "$CONF/conf.d"
grep -qE "^include_dir *= *'conf.d'" "$CONF/postgresql.conf" ||
  echo "include_dir = 'conf.d'" >> "$CONF/postgresql.conf"
cat > "$CONF/conf.d/printos.conf" <<EOF
# Written by PrintOS server/native/install.sh. Running it again overwrites this file.
listen_addresses = 'localhost,$IP'
ssl = on
ssl_cert_file = '$CERTDIR/server.crt'
ssl_key_file = '$CERTDIR/server.key'
ssl_min_protocol_version = 'TLSv1.2'
password_encryption = 'scram-sha-256'
hba_file = '$CONF/printos_hba.conf'
ident_file = '$CONF/printos_ident.conf'
max_connections = 20
log_connections = on
EOF
sed "s#@ALLOW@#$ALLOW#" "$HERE/pg_hba.conf" > "$CONF/printos_hba.conf"
cat > "$CONF/printos_ident.conf" <<'EOF'
# MAPNAME  SYSTEM-USER      DATABASE-USER
janitor    printos-janitor  printos_janitor
EOF
chown postgres:postgres "$CONF/conf.d/printos.conf" "$CONF/printos_hba.conf" "$CONF/printos_ident.conf"
chmod 640 "$CONF/printos_hba.conf" "$CONF/printos_ident.conf"

systemctl enable -q "postgresql@$PGVER-main"
systemctl restart "postgresql@$PGVER-main"
for _ in $(seq 30); do pg_isready -q && break; sleep 1; done
pg_isready -q || { echo "PostgreSQL did not start. See: journalctl -u postgresql@$PGVER-main" >&2; exit 1; }

echo "== Database, roles and schema"
[ "$(sql -c "SELECT 1 FROM pg_roles WHERE rolname = 'printos_admin'")" = 1 ] ||
  sql -c "CREATE ROLE printos_admin NOLOGIN"
# UTF-8 is required: under SQL_ASCII the driver returns text as bytes, so names and page types break.
[ "$(sql -c "SELECT 1 FROM pg_database WHERE datname = 'printos'")" = 1 ] ||
  sql -c "CREATE DATABASE printos OWNER printos_admin TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C.UTF-8' LC_CTYPE 'C.UTF-8'"
ENC="$(sql -d printos -c "SHOW server_encoding")"
if [ "$ENC" != "UTF8" ]; then
  echo "The printos database is $ENC, not UTF8. Drop it (DROP DATABASE printos WITH (FORCE)) and run this again." >&2
  exit 1
fi
if [ "$(sql -c "SELECT 1 FROM pg_roles WHERE rolname = 'printos_app'")" != 1 ]; then
  POSTGRES_USER=postgres POSTGRES_DB=printos \
  PRINTOS_APP_PASSWORD="$APP_PASSWORD" PRINTOS_JANITOR_PASSWORD="$JANITOR_PASSWORD" \
    runuser -u postgres -- bash -s < "$SERVER/initdb/01-roles.sh"
  echo "Created roles printos_app and printos_janitor."
else
  # Keep the role in step with .env, in case the file was replaced.
  sql -v pw="$APP_PASSWORD" <<'SQL'
ALTER ROLE printos_app PASSWORD :'pw';
SQL
fi
if [ "$(sql -d printos -c "SELECT to_regclass('public.settings') IS NOT NULL")" != t ]; then
  # Owned by printos_admin, as in the container setup, so the owner bypasses row-level security.
  runuser -u postgres -- psql -X -q -v ON_ERROR_STOP=1 -d printos \
    -c 'SET ROLE printos_admin' -f - < "$SERVER/schema.sql"
  echo "Created the schema."
else
  echo "Schema already exists. Not changed (write a migration to change it)."
fi

echo "== Expiry job (every 10 minutes)"
id printos-janitor >/dev/null 2>&1 ||
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin printos-janitor
cat > /etc/systemd/system/printos-janitor.service <<EOF
[Unit]
Description=PrintOS: delete expired scans and enforce the size limit
After=postgresql@$PGVER-main.service

[Service]
Type=oneshot
User=printos-janitor
WorkingDirectory=/
ExecStart=/usr/bin/psql -X -q -tA -v ON_ERROR_STOP=1 -d printos -U printos_janitor -c "SELECT printos_purge_expired() AS removed"
NoNewPrivileges=yes
EOF
cat > /etc/systemd/system/printos-janitor.timer <<'EOF'
[Unit]
Description=PrintOS: run the expiry job every 10 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=10min

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable -q --now printos-janitor.timer
systemctl start printos-janitor.service

cat <<EOF

Done. PostgreSQL $PGVER is listening on $IP:5432 (TLS only).
  Print server may connect from:  $ALLOW
  Print server password:          APP_PASSWORD in $ENVFILE
  Certificate for the print server: $CERTDIR/server.crt  (names: $NAME, $IP)
Next: run $HERE/check.sh
EOF
