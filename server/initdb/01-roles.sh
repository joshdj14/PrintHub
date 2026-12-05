#!/bin/bash
# Creates the two network roles on first start. Passwords come from the container
# environment, never from a file in the repository.
set -euo pipefail

: "${PRINTOS_APP_PASSWORD:?PRINTOS_APP_PASSWORD is not set}"
: "${PRINTOS_JANITOR_PASSWORD:?PRINTOS_JANITOR_PASSWORD is not set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_pw="$PRINTOS_APP_PASSWORD" -v janitor_pw="$PRINTOS_JANITOR_PASSWORD" <<'SQL'
-- Used by the print server.
CREATE ROLE printos_app
  LOGIN PASSWORD :'app_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 8;

-- Used by the janitor container. Can only run printos_purge_expired().
CREATE ROLE printos_janitor
  LOGIN PASSWORD :'janitor_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 2;
SQL
