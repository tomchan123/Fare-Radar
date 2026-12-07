#!/bin/sh
set -eu
umask 077
: "${BACKUP_DIR:?Set BACKUP_DIR to a mounted off-device directory}"
: "${BACKUP_RECIPIENT:?Set BACKUP_RECIPIENT to a public age recipient}"
test -d "$BACKUP_DIR"
command -v age >/dev/null
final="$BACKUP_DIR/fareradar-$(date -u +%Y%m%dT%H%M%SZ)-$$.dump.age"
work=$(mktemp -d "$BACKUP_DIR/.fareradar.XXXXXXXX")
trap 'rm -f "$work/backup.age" "$work/input"; rmdir "$work"' EXIT
trap 'exit 1' INT TERM
# A FIFO avoids writing an unencrypted dump to disk and keeps both exit statuses observable.
mkfifo "$work/input"
age -r "$BACKUP_RECIPIENT" -o "$work/backup.age" < "$work/input" &
encryption=$!
dump_status=0
docker compose exec -T db pg_dump -U fareradar_backup --format=custom --no-owner --no-acl fareradar > "$work/input" || dump_status=$?
encryption_status=0
wait "$encryption" || encryption_status=$?
test "$dump_status" -eq 0 && test "$encryption_status" -eq 0
mv "$work/backup.age" "$final"
shasum -a 256 "$final" | awk '{print $1}' > "$final.sha256"
printf '%s\n' "$final"
