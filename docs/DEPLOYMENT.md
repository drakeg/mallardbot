# Deployment

| Setting | Default | Purpose |
|---|---|---|
| `MALLARDBOT_BIND` | `0.0.0.0` | Compose only. `127.0.0.1` limits access to the Docker host. |
| `MALLARDBOT_PORT` | `8098` | Compose only. Published port. |
| `MALLARDBOT_RUNNER_MEMORY` | `1g` | Compose only. Memory for one agent command, including its temporary files. |
| `MALLARDBOT_RUNNER_CPUS` | `1` | Compose only. Processors for agent commands. |
| `MALLARDBOT_EDGE_NET` | `172.30.98` | HTTPS deployment only. First three numbers of its internal network. Change it if Docker reports that the address pool overlaps. |
| `MALLARDBOT_PUBLIC_URL` | none | The one address users open, such as `https://ai.example.com`. Other host names and origins are refused, an `https` address makes cookies Secure, and notifications link to it. |
| `MALLARDBOT_TRUSTED_PROXIES` | none | Comma-separated IPs or CIDR networks of your reverse proxies. `X-Forwarded-For` and `X-Forwarded-Proto` from anyone else are ignored. |
| `MALLARDBOT_SECURE_COOKIE` | `0` | `1` always marks cookies Secure. Not needed with an `https` public URL. |
| `MALLARDBOT_MODEL_TIMEOUT` | `300` | Seconds a model may send nothing before the run is stopped, up to 3600. |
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

## Forgotten password

On the server, in the folder with `compose.yaml`:

```bash
docker compose exec mallardbot python -m app.recover            # the owner
docker compose exec mallardbot python -m app.recover --list     # show the accounts
docker compose exec mallardbot python -m app.recover USERNAME   # someone else
```

It asks for a new password twice and signs that account out everywhere. Agents, conversations and connected accounts are kept. The app can stay running. After ten failed sign-ins, wait five minutes or run `docker compose restart mallardbot`. Anyone who can run commands on the server can do this, so protect access to it.

## Reaching it from the internet

Telegram, Discord and schedules need only outgoing connections. Webhooks from internet services, and most MCP sign-in servers, need the HTTPS setup above: they must reach `/hooks/…`, or send browsers back to `/oauth/mcp/callback`, at your public address. Changing `MALLARDBOT_PUBLIC_URL` later means registering that return address again if you entered a client ID by hand. The app's own access log hides webhook addresses and sign-in codes; check that your proxy's log does too.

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

### From the browser

The owner can do both under **Settings → Backup and restore**. To move to another computer, open the new installation and choose **Restore a backup** on its first-run page instead of creating an account. Restoring over an installation in use replaces everything, signs everyone out, and first saves the present state in `backups/` in the data directory. The last three are kept and can be downloaded from the same panel. Uploads are limited to 2 GB and the file is checked completely before anything changes.

### From the command line

Restore into a new, empty installation; one that already has accounts, a key or files is refused. Stop the app first:

```bash
docker compose run --rm -T mallardbot python -m app.backup restore - < mallardbot-backup.tar.gz
docker compose up -d
```

Every file is checked before anything is written. Backups move between SQLite and PostgreSQL. Active schedules and chat bots resume in the restored copy, so pause them if the original is still running. Two copies cannot share one Telegram bot. The backup also holds MCP sign-ins and GitHub tokens.

### PostgreSQL 17 to 19 migration

Fresh deployments use PostgreSQL 19 and a new postgres19-data volume mounted at /var/lib/postgresql. Existing PostgreSQL 17 installations MUST migrate before starting the new application. Never delete the original volume.

1. With the old release and its original compose files, stop the application service (not postgres).
2. Run `docker compose -f compose.yaml -f deploy/compose.postgres.yaml exec -T postgres pg_dump -U mallardbot -Fc mallardbot > mallardbot-pg17.dump`. Protect this backup as sensitive data.
3. Stop the old stack without -v. Keep the original application data volume and encryption key.
4. Update the checkout. Start only postgres with the new compose files and the same POSTGRES_PASSWORD. Wait for healthy status.
5. Restore into the fresh database: `docker compose -f compose.yaml -f deploy/compose.postgres.yaml exec -T postgres pg_restore --exit-on-error --single-transaction -U mallardbot -d mallardbot < mallardbot-pg17.dump`.
6. Start the application and verify login, agents, chats, files and schedules. Keep the old volume and dump until acceptance. For rollback before accepting new writes, stop the new stack and restart the old release with its original volume. Writes made after cutover require a separate reconciliation plan.

Never run this procedure against an already populated target. External PostgreSQL installations require their administrator's migration procedure. Future major updates require a tested migration; minor and patch updates remain enabled.
