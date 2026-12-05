# PrintOS storage server

A PostgreSQL container that holds everything PrintOS keeps: recent scans (48 hours), favourite email recipients, settings, activity and the PIN hash. The print server stores nothing durable of its own.

There are two ways to run it. Both use the same `schema.sql` and role script.

- **Native (recommended on Proxmox):** PostgreSQL 16 installed directly in a Debian 12 LXC container or VM, with the expiry job as a systemd timer. No Docker. See [Native install](#native-install-debian-12-lxc-or-vm).
- **Docker Compose:** for a machine that already runs Docker. See [Set up with Docker](#set-up-with-docker).

## Native install (Debian 12 LXC or VM)

On the Proxmox host, create an unprivileged Debian 12 container (1 GB RAM, 8 GB disk, a static IP), then inside it, as root:

```
apt-get update && apt-get install -y git
git clone -b claude/pi-printer-server-gui-sfk6ww https://github.com/joshdj14/PrintHub
./PrintHub/server/native/install.sh 192.168.0.0/24     # who may connect: the print server's address
./PrintHub/server/native/check.sh
```

`install.sh` does the following:

- Installs PostgreSQL 16 from apt.postgresql.org (Debian 12 ships 15).
- Creates `server/.env` with random passwords (mode 600) if it does not exist.
- Makes a TLS certificate in `/etc/printos/certs` for the container's hostname and IP.
- Writes `conf.d/printos.conf` (listen on localhost and the LAN address only, TLS on) and the access rules from `native/pg_hba.conf`.
- Creates the roles and schema if missing, and a `printos-janitor.timer` that runs the expiry function every 10 minutes.

Run it again with the print server's own address (for example `192.168.0.60/32`) once you know it. Running it again keeps the data, passwords and certificate.

Differences from the Docker setup:

- `printos_admin` owns the database but cannot log in at all. Administer as the `postgres` system user: `runuser -u postgres -- psql -d printos`.
- The janitor runs as the system user `printos-janitor` and logs in over the local socket by peer authentication, so it needs no password and no network access.
- `ADMIN_PASSWORD` is not used.

`check.sh` runs the checks from [Check that it works](#check-that-it-works) on the server itself. It also inserts one already-expired test scan to check the triggers, row-level security and the expiry job. When the allowed range is a single print server, the TLS login test has to be run from that print server instead.

Backups on a native install:

```
runuser -u postgres -- pg_dump -d printos --table=favourites --table=settings --table=auth > printos-config.sql
```

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | The database and a small expiry job (the "janitor") |
| `schema.sql` | Tables, triggers, row-level security, privileges and the expiry function |
| `initdb/01-roles.sh` | Creates the two network roles, using passwords from `.env` |
| `pg_hba.conf` | Who may connect, from where. TLS is required |
| `gen-certs.sh` | Makes a self-signed TLS certificate for the server |
| `.env.example` | Template for the three passwords |
| `native/install.sh` | Native install on Debian 12, no Docker |
| `native/check.sh` | Runs the checks below on a native install |
| `native/pg_hba.conf` | Access rules for the native install |

## Set up with Docker

Run it on a Proxmox VM, or an LXC container with nesting enabled so Docker works.

You need Docker with the Compose plugin and `openssl`.

```
cd server
cp .env.example .env
# fill in the three passwords, one per line:  openssl rand -base64 24 | tr -d '/+=' | cut -c1-24
./gen-certs.sh homeserver.lan 192.168.0.50     # your server's name and IP
```

Then edit `pg_hba.conf` and replace `192.168.0.0/24` on the `printos_app` line with the print server's own address, for example `192.168.0.60/32`.

```
docker compose up -d
docker compose logs -f db       # wait for "database system is ready to accept connections"
```

The roles and schema are created on the first start of an empty volume only. To change the schema later, write a migration. Editing `schema.sql` does not change an existing database.

## Check that it works

From the print server (or any machine allowed by `pg_hba.conf`), with `server.crt` copied over:

```
psql "host=homeserver.lan dbname=printos user=printos_app sslmode=verify-full sslrootcert=server.crt" -c "SELECT key FROM settings"
```

You should see `retention_hours`, `storage_limit_mb` and `share_name`. A connection without TLS, from another address, or as `printos_admin` should be refused.

## How it is locked down

- **Three roles.** `printos_admin` owns everything and cannot connect over the network. `printos_app` is what the print server uses. `printos_janitor` can run one function and read nothing.
- **TLS only.** `pg_hba.conf` uses `hostssl` and rejects everything else.
- **Expired scans are invisible to the print server.** Row-level security hides them even if the janitor is late. The janitor deletes them every 10 minutes and removes the oldest scans first if the size limit is exceeded.
- **Page counts and sizes are maintained by the database,** so the size limit does not depend on the app being honest.
- **Put a firewall in front.** The `pg_hba.conf` address is one layer. Also allow port 5432 only from the print server in your Proxmox or router firewall, and set `BIND_ADDRESS` in `.env`.

## Backups

The scan data is disposable (48 hours). Favourites and settings are worth keeping:

```
docker compose exec db pg_dump -U printos_admin -d printos \
  --table=favourites --table=settings --table=auth > printos-config.sql
```

Or back up the whole `printos_pgdata` Docker volume with the rest of your home server.

## Tested and not tested

Tested against a local PostgreSQL 16: the role script (including passwords with quotes), `schema.sql`, the expiry and size-limit function, the row-level security rules, privilege denials, and the page counting and expiry triggers.

Native install (`native/`): run on a real Debian 12 LXC (unprivileged, nesting on) on Proxmox VE 8.2, 2026-12-05. `install.sh` completed and `check.sh` passed 14 of 14 checks: TLS login with `verify-full`, encrypted connection, wrong password refused, no-TLS refused, `printos_admin` refused over the network, janitor cannot read scans, app role cannot run the purge, page count and size triggers, expired scans hidden from the app role, and the expiry job deleting an expired scan. The first run found two bugs (certificate owner, locale noise in `check.sh`), both fixed.

Native install, tested from a real print server (a Raspberry Pi on a different subnet, 2026-12-05): with the access rule narrowed to the Pi's address, `printos_app` logged in with `sslmode=verify-full` and read the settings, the connection was TLS 1.3, and a login without TLS was refused. The server's own address was refused once outside the allowed range (`check.sh`, 10 of 10).

Native install, not tested: running `install.sh` a second time was done only to change the allowed address (data kept), not as an upgrade, and a reboot of the container. The allowed address is the Pi's DHCP address: reserve it in your router, or the database refuses the Pi if it changes.

Not tested: `docker compose up` itself, because the build environment had no Docker daemon. The Compose file passes `docker compose config` but has never been started. Expect to fix small things, most likely certificate ownership (`gen-certs.sh` sets it to uid 999, which the official image uses) or the subnet in `docker-compose.yml` if `172.30.30.0/24` clashes with something on your host.
