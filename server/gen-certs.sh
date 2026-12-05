#!/bin/bash
# Creates a self-signed TLS certificate for the storage server in ./certs.
#
#   ./gen-certs.sh <hostname> [ip-address]
#   ./gen-certs.sh homeserver.lan 192.168.0.50
#
# Copy certs/server.crt to the print server and use it as the trusted certificate
# (sslmode=verify-full, sslrootcert=server.crt) so the connection cannot be intercepted.
set -euo pipefail

HOST="${1:?Usage: ./gen-certs.sh <hostname> [ip-address]}"
IP="${2:-}"
DIR="${CERT_DIR:-$(cd "$(dirname "$0")" && pwd)/certs}"
# The official postgres image runs as uid 999. The native installer passes postgres:postgres.
OWNER="${CERT_OWNER:-999:999}"

mkdir -p "$DIR"

SAN="DNS:${HOST}"
[ -n "$IP" ] && SAN="${SAN},IP:${IP}"

openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 3650 \
  -subj "/CN=${HOST}" \
  -addext "subjectAltName=${SAN}" \
  -keyout "$DIR/server.key" -out "$DIR/server.crt" 2>/dev/null

chmod 644 "$DIR/server.crt"
chmod 600 "$DIR/server.key"

# The official postgres image runs as uid 999 and refuses a key it does not own.
if [ "$(id -u)" -eq 0 ]; then
  chown 999:999 "$DIR/server.key" "$DIR/server.crt"
elif command -v sudo >/dev/null 2>&1; then
  sudo chown 999:999 "$DIR/server.key" "$DIR/server.crt"
else
  echo "Run as root, or run: chown 999:999 $DIR/server.key $DIR/server.crt" >&2
fi

echo "Created $DIR/server.crt and $DIR/server.key (valid for 10 years)."
echo "Certificate names: ${SAN}"
