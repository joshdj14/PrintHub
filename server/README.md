# PrintOS storage server

A PostgreSQL container that holds everything PrintOS keeps: recent scans (48 hours), favourite email recipients, settings, activity and the PIN hash. The print server stores nothing durable of its own.

Run it on your home server: a Proxmox VM, or an LXC container with nesting enabled so Docker works.

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | The database and a small expiry job (the "janitor") |
| `schema.sql` | Tables, triggers, row-level security, privileges and the expiry function |
| `initdb/01-roles.sh` | Creates the two network roles, using passwords from `.env` |
| `pg_hba.conf` | Who may connect, from where. TLS is required |
| `gen-certs.sh` | Makes a self-signed TLS certificate for the server |
| `.env.example` | Template for the three passwords |

## Set up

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

Not tested: `docker compose up` itself, because the build environment had no Docker daemon. The Compose file passes `docker compose config` but has never been started. Expect to fix small things, most likely certificate ownership (`gen-certs.sh` sets it to uid 999, which the official image uses) or the subnet in `docker-compose.yml` if `172.30.30.0/24` clashes with something on your host.
