#!/usr/bin/env bash
# Runs the HTTPS and PostgreSQL deployment, then restores its backup into a second, SQLite installation.
set -euo pipefail
cd "$(dirname "$0")/.."
export MALLARDBOT_DOMAIN=localhost:18443 MALLARDBOT_HTTP_PORT=18080 MALLARDBOT_HTTPS_PORT=18443 POSTGRES_PASSWORD=smoke$RANDOM MALLARDBOT_PORT=18099 MALLARDBOT_BIND=127.0.0.1
https=(docker compose -p mallardbot-smoke -f compose.yaml -f deploy/compose.https.yaml -f deploy/compose.postgres.yaml)
plain=(docker compose -p mallardbot-smoke2 -f compose.yaml)
work=$(mktemp -d)
cleanup() { status=$?; [ $status = 0 ] || "${https[@]}" logs --tail 40 || true; "${https[@]}" down -v >/dev/null 2>&1 || true; "${plain[@]}" down -v >/dev/null 2>&1 || true; rm -rf "$work"; exit $status; }
trap cleanup EXIT
creds='{"username":"owner","password":"smoke-password-1234"}'
post() { curl -sk --max-time 20 -H 'Content-Type: application/json' -d "$creds" "$@"; }
wait_for() { for _ in $(seq 60); do curl -skf --max-time 3 -o /dev/null "$1" && return; sleep 1; done; echo "no answer from $1"; return 1; }

"${https[@]}" up -d --build --quiet-pull
wait_for https://localhost:18443/api/state
post -D "$work/headers" -H 'X-Forwarded-For: 6.6.6.6' https://localhost:18443/api/bootstrap | grep -q '"owner"'
grep -qi 'set-cookie:.*secure' "$work/headers"
grep -qi '^strict-transport-security' "$work/headers"
[ "$(curl -sk -o /dev/null -w '%{http_code}' -H 'Origin: https://evil.test' -H 'Content-Type: application/json' -d "$creds" https://localhost:18443/api/login)" = 400 ]
echo "PASS owner setup over HTTPS on PostgreSQL"
"${https[@]}" exec -T mallardbot python - < scripts/runner_check.py
"${https[@]}" exec -T mallardbot python -m app.backup create - > "$work/backup.tar.gz"
"${plain[@]}" run --rm -T mallardbot python -m app.backup restore - < "$work/backup.tar.gz"
"${plain[@]}" up -d
wait_for http://127.0.0.1:18099/healthz
post http://127.0.0.1:18099/api/login | grep -q '"owner"'
echo "PASS backup restored into a new SQLite installation. DOCKER_SMOKE_SUCCESS"
