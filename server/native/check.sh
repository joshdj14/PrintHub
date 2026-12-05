#!/bin/bash
# Checks a native PrintOS storage server. Run as root on the server after install.sh.
# It adds one test scan that has already expired and checks the expiry job removes it.
# Prints PASS, FAIL or SKIP per check and exits non-zero if anything failed.
set -uo pipefail
export LANG=C.UTF-8 LC_ALL=C.UTF-8   # keeps perl locale warnings out of captured output

HERE="$(cd "$(dirname "$0")" && pwd)"
SERVER="$(dirname "$HERE")"
CONF=/etc/postgresql/16/main
CERT=/etc/printos/certs/server.crt
IP="$(hostname -I | tr ' ' '\n' | grep -E '^[0-9]+(\.[0-9]+){3}$' | head -1)"
APP_PASSWORD="$(sed -n 's/^APP_PASSWORD=//p' "$SERVER/.env" | tail -1)"
cd /

passed=0; failed=0
pass() { echo "PASS  $1"; passed=$((passed + 1)); }
fail() { echo "FAIL  $1"; [ -n "${2:-}" ] && echo "      $2"; failed=$((failed + 1)); }
skip() { echo "SKIP  $1"; }
check() { if [ "$2" = "$3" ]; then pass "$1"; else fail "$1" "expected '$3', got '$2'"; fi; }

su_sql() { runuser -u postgres -- psql -X -q -tA -v ON_ERROR_STOP=1 -d printos "$@" 2>&1; }
# Connect over the LAN address, as the print server would.
net_sql() {  # user sslmode password sql
  PGPASSWORD="$3" psql -X -q -tA -v ON_ERROR_STOP=1 \
    "host=$IP dbname=printos user=$1 sslmode=$2 sslrootcert=$CERT connect_timeout=5" -c "$4" 2>&1
}
app_sql() { net_sql printos_app verify-full "$APP_PASSWORD" "$1"; }
janitor_sql() { runuser -u printos-janitor -- psql -X -q -tA -d printos -U printos_janitor -c "$1" 2>&1; }

ip2int() { local IFS=.; set -- $1; echo $(( ($1 << 24) + ($2 << 16) + ($3 << 8) + $4 )); }
in_cidr() {  # ip cidr
  local net="${2%/*}" bits="${2#*/}"
  local mask=$(( bits == 0 ? 0 : (0xFFFFFFFF << (32 - bits)) & 0xFFFFFFFF ))
  [ $(( $(ip2int "$1") & mask )) -eq $(( $(ip2int "$net") & mask )) ]
}

echo "Server address: $IP"
ALLOW="$(awk '$1 == "hostssl" && $3 == "printos_app" {print $4}' "$CONF/printos_hba.conf")"
echo "printos_app allowed from: $ALLOW"
echo

# --- service and listening addresses
check "PostgreSQL is running" "$(systemctl is-active postgresql@16-main)" active
check "Database encoding is UTF8" "$(su_sql -c "SHOW server_encoding")" UTF8
check "Expiry timer is active" "$(systemctl is-active printos-janitor.timer)" active
listen="$(ss -Hltn 'sport = :5432' | awk '{print $4}' | sort | tr '\n' ' ')"
if echo "$listen" | grep -qE '(^| )(0\.0\.0\.0|\*|\[::\]):5432'; then
  fail "Listens only on localhost and $IP" "listening on: $listen"
else
  pass "Listens only on localhost and $IP ($listen)"
fi

# --- who may connect
if in_cidr "$IP" "$ALLOW"; then
  check "printos_app connects with TLS (verify-full) and reads settings" \
    "$(app_sql "SELECT string_agg(key, ',' ORDER BY key) FROM settings")" \
    "retention_hours,share_name,storage_limit_mb"
  check "That connection is encrypted" \
    "$(app_sql "SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()")" t
  out="$(net_sql printos_app verify-full wrong-password "SELECT 1")"
  if echo "$out" | grep -q "password authentication failed"; then pass "Wrong password is refused"
  else fail "Wrong password is refused" "$out"; fi
  skip "Connection from an address outside $ALLOW is refused (this server is inside it; narrow ALLOW to the print server and run again)"
else
  out="$(app_sql "SELECT 1")"
  if echo "$out" | grep -q "rejects connection"; then
    pass "printos_app from this address (outside $ALLOW) is refused"
  else fail "printos_app from this address (outside $ALLOW) is refused" "$out"; fi
  skip "printos_app TLS login (run from the print server, see server/README.md)"
fi

out="$(net_sql printos_app disable "$APP_PASSWORD" "SELECT 1")"
if echo "$out" | grep -q "rejects connection"; then pass "Connection without TLS is refused"
else fail "Connection without TLS is refused" "$out"; fi

out="$(net_sql printos_admin require x "SELECT 1")"
if echo "$out" | grep -q "rejects connection"; then pass "printos_admin over the network is refused"
else fail "printos_admin over the network is refused" "$out"; fi

# --- privileges
out="$(janitor_sql "SELECT count(*) FROM scans")"
if echo "$out" | grep -q "permission denied"; then pass "Janitor cannot read scans"
else fail "Janitor cannot read scans" "$out"; fi

if in_cidr "$IP" "$ALLOW"; then
  out="$(app_sql "SELECT printos_purge_expired()")"
  if echo "$out" | grep -q "permission denied"; then pass "printos_app cannot run the purge function"
  else fail "printos_app cannot run the purge function" "$out"; fi
fi

# --- triggers, row-level security and expiry
id="$(su_sql -c "INSERT INTO scans (name, format, expires_at)
                 VALUES ('printos-check', 'pdf', now() - interval '1 minute') RETURNING id")"
if ! [[ "$id" =~ ^[0-9a-f-]{36}$ ]]; then
  fail "Insert a test scan" "$id"
else
  su_sql -c "INSERT INTO scan_pages (scan_id, page_no, mime_type, data)
             VALUES ('$id', 1, 'image/jpeg', '\\x00010203')" >/dev/null
  check "Page count and size are kept by the database" \
    "$(su_sql -c "SELECT page_count || '/' || size_bytes FROM scans WHERE id = '$id'")" "1/4"
  if in_cidr "$IP" "$ALLOW"; then
    check "printos_app cannot see the expired scan" \
      "$(app_sql "SELECT count(*) FROM scans WHERE id = '$id'")" 0
  fi
  if systemctl start printos-janitor.service; then pass "Expiry job runs"
  else fail "Expiry job runs" "see: journalctl -u printos-janitor.service"; fi
  check "Expiry job deleted the expired scan and its pages" \
    "$(su_sql -c "SELECT (SELECT count(*) FROM scans WHERE id = '$id') + (SELECT count(*) FROM scan_pages WHERE scan_id = '$id')")" 0
fi

echo
echo "$passed passed, $failed failed."
[ "$failed" -eq 0 ]
