#!/bin/sh
set -eu
umask 077
: "${BACKUP_FILE:?Set BACKUP_FILE to the encrypted dump}"
: "${BACKUP_IDENTITY:?Set BACKUP_IDENTITY to the age identity file}"
test "$(shasum -a 256 "$BACKUP_FILE" | awk '{print $1}')" = "$(cat "$BACKUP_FILE.sha256")"
restore_db="fareradar_restore_$(date +%s)_$$"
work=$(mktemp -d)
trap 'rm -f "$work/input"; rmdir "$work"; docker compose exec -T db dropdb -U postgres --if-exists "$restore_db"' EXIT
trap 'exit 1' INT TERM
docker compose exec -T db createdb -U postgres "$restore_db"
mkfifo "$work/input"
age -d -i "$BACKUP_IDENTITY" "$BACKUP_FILE" > "$work/input" &
decryption=$!
restore_status=0
docker compose exec -T db pg_restore -U postgres -d "$restore_db" --exit-on-error --no-owner --no-acl < "$work/input" || restore_status=$?
decryption_status=0
wait "$decryption" || decryption_status=$?
test "$restore_status" -eq 0 && test "$decryption_status" -eq 0
docker compose exec -T db psql -U postgres -d "$restore_db" -v ON_ERROR_STOP=1 <<'SQL'
UPDATE notification_outbox SET status='expired', lease_token=NULL, lease_until=NULL
WHERE status IN ('queued','retry','sending');
SELECT (SELECT count(*) FROM flight_watches) AS watches,
       (SELECT count(*) FROM fare_observations) AS observations,
       (SELECT count(*) FROM procrastinate_jobs) AS jobs,
       (SELECT count(*) FROM notification_outbox WHERE status IN ('queued','retry','sending')) AS deliverable;
SELECT version_num FROM alembic_version;
SQL
