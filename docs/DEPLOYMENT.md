# Deployment

| Setting | Default | Purpose |
|---|---|---|
| `MALLARDBOT_BIND` | `0.0.0.0` | Compose only. `127.0.0.1` limits access to the Docker host. |
| `MALLARDBOT_PORT` | `8098` | Compose only. Published port. |
| `MALLARDBOT_PUBLIC_URL` | none | The one address users open, such as `https://ai.example.com`. Other host names and origins are refused, an `https` address makes cookies Secure, and notifications link to it. |
| `MALLARDBOT_TRUSTED_PROXIES` | none | Comma-separated IPs or CIDR networks of your reverse proxies. `X-Forwarded-For` and `X-Forwarded-Proto` from anyone else are ignored. |
| `MALLARDBOT_SECURE_COOKIE` | `0` | `1` always marks cookies Secure. Not needed with an `https` public URL. |
| `DATABASE_URL` | SQLite in the data directory | For example `postgresql://user:password@host/name`. Percent-encode special characters in the password. |

Put settings in a `.env` file beside `compose.yaml`.

## Local network

`docker compose up -d --build`, then open `http://<host IP>:8098` from any device. If other devices cannot connect, allow Docker through the host's firewall. Leave `MALLARDBOT_PUBLIC_URL` unset if you use both `localhost` and the IP address.

Docker Desktop on Mac and Windows hides device addresses, so all devices share one failed sign-in limit: ten failures in five minutes pause sign-in for everyone.

## HTTPS

With a domain that points to the host and ports 80 and 443 open:

```bash
MALLARDBOT_DOMAIN=ai.example.com docker compose -f compose.yaml -f deploy/compose.https.yaml up -d --build
```

Caddy obtains the certificate, and the app is reachable only through it.

With your own proxy, set `MALLARDBOT_PUBLIC_URL`, bind the app to `127.0.0.1`, and set `MALLARDBOT_TRUSTED_PROXIES` to the address the app sees the proxy connect from. If forwarded headers arrive from an unlisted address, the app logs that address once. The proxy must pass the original host, append the client address and set the scheme. For nginx:

```nginx
proxy_set_header Host $http_host;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_buffering off;
```

Without a trusted proxy setting, everyone behind the proxy shares one address, so ten failed sign-ins by one person block sign-in for all of them for five minutes.

## PostgreSQL

```bash
POSTGRES_PASSWORD=<letters and digits> docker compose -f compose.yaml -f deploy/compose.postgres.yaml up -d --build
```

Run one app process even with PostgreSQL. To move from SQLite, create a backup, then restore it with the PostgreSQL files selected.

## Upgrades

The app upgrades its database at startup, in one transaction, and adopts databases made by v0.1 and v0.2. If an upgrade fails, the database is left as it was and the app does not start. There is no downgrade, so create a backup first. To back up a v0.1 or v0.2 installation, stop it, build the new image and run the backup before starting the new version:

```bash
docker compose stop && docker compose build
docker compose run --rm -T mallardbot python -m app.backup create - > mallardbot-backup.tar.gz
docker compose up -d
```

## Backup and restore

```bash
docker compose exec -T mallardbot python -m app.backup create - > mallardbot-backup.tar.gz
docker compose exec -T mallardbot python -m app.backup verify - < mallardbot-backup.tar.gz
```

A backup holds the database, the encryption key and all workspace files. It works while the app is running and does not include sign-in sessions. **Anyone with the file can read everything in it, including provider API keys.**

Restore into a new, empty installation; one that already has accounts, a key or files is refused. Stop the app first:

```bash
docker compose run --rm -T mallardbot python -m app.backup restore - < mallardbot-backup.tar.gz
docker compose up -d
```

Every file is checked before anything is written. Backups move between SQLite and PostgreSQL. Active schedules resume in the restored copy, so pause them if the original is still running.

### PostgreSQL major upgrades
The bundled PostgreSQL 17 deployment uses the existing /var/lib/postgresql/data volume layout. Do not change the major image tag in place. PostgreSQL 18 and later change the default data layout. Back up and verify restoration, then test a logical dump/restore or pg_upgrade on a separate volume before switching production. Retain the old volume for rollback. Renovate major updates for PostgreSQL are disabled; minor and patch updates remain eligible.
