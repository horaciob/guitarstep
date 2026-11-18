#!/bin/sh
# Backups of the web service, made every day and checked (the `backup` service in compose.yaml).
#
# Each run writes OUT_DIR/guitarr-<date>.sql (the database) and guitarr-<date>-files.tar.gz (the users' files, without
# caches), the same pair `make backup` makes and `make restore FROM=…` puts back. Then it checks the dump: it is
# restored into a scratch database and its tables are counted, so a backup that can't be put back is noticed the
# day it's made, not the day it's needed. The newest KEEP pairs are kept.
#
#   PGHOST, PGUSER, PGPASSWORD, PGDATABASE   the database (libpq's usual variables)
#   DATA_DIR (/data)  OUT_DIR (/backups)  KEEP (14)  HOUR (3: the hour of the day it runs, UTC)
#   ONCE=1            one backup now, then exit (for testing, or a cron job of your own)
#
# OUT_DIR is a folder on the host (./backups): copy it somewhere else too (another disk, rclone, rsync), since a
# backup on the same machine doesn't survive losing the machine.
set -eu

DATA_DIR=${DATA_DIR:-/data}
OUT_DIR=${OUT_DIR:-/backups}
KEEP=${KEEP:-14}
HOUR=${HOUR:-3}
export PGOPTIONS="${PGOPTIONS:-} -c client_min_messages=warning"

log() { echo "[backup] $(date -u +%Y-%m-%dT%H:%M:%SZ) $*"; }

one() {
    name="guitarr-$(date -u +%Y%m%d-%H%M%S)"
    mkdir -p "$OUT_DIR"
    pg_dump --clean --if-exists --no-owner > "$OUT_DIR/$name.sql.part"
    mv "$OUT_DIR/$name.sql.part" "$OUT_DIR/$name.sql"
    if [ -d "$DATA_DIR" ]; then
        tar czf "$OUT_DIR/$name-files.tar.gz.part" -C "$DATA_DIR" --exclude=./cache --exclude='./users/*/cache' .
        mv "$OUT_DIR/$name-files.tar.gz.part" "$OUT_DIR/$name-files.tar.gz"
    fi
    check "$OUT_DIR/$name.sql" || return 1
    log "saved $name ($(du -sh "$OUT_DIR/$name.sql" | cut -f1) database)"
    tidy
}

# Restores the dump into a scratch database and compares the number of users with the live one.
check() {
    scratch="guitarr_backup_check"
    psql -q -d postgres -c "DROP DATABASE IF EXISTS $scratch" >/dev/null
    psql -q -d postgres -c "CREATE DATABASE $scratch" >/dev/null
    if ! psql -q -v ON_ERROR_STOP=1 -d "$scratch" -f "$1" >/dev/null 2>"$1.check.log"; then
        log "CHECK FAILED: $1 doesn't restore (see $1.check.log)"
        psql -q -d postgres -c "DROP DATABASE IF EXISTS $scratch" >/dev/null
        mv "$1" "$1.broken"
        return 1
    fi
    live=$(psql -tAq -c "SELECT count(*) FROM users")
    restored=$(psql -tAq -d "$scratch" -c "SELECT count(*) FROM users")
    psql -q -d postgres -c "DROP DATABASE $scratch" >/dev/null
    rm -f "$1.check.log"
    if [ "$restored" -eq 0 ] && [ "$live" -gt 0 ]; then
        log "CHECK FAILED: $1 restores with no users ($live live)"
        mv "$1" "$1.broken"
        return 1
    fi
    log "checked: it restores ($restored users)"
}

# Keeps the newest KEEP backups.
tidy() {
    ls -1 "$OUT_DIR"/guitarr-*.sql 2>/dev/null | sort -r | tail -n +"$((KEEP + 1))" | while read -r old; do
        rm -f "$old" "${old%.sql}-files.tar.gz"
        log "removed $(basename "${old%.sql}")"
    done
}

if [ "${ONCE:-}" = "1" ]; then
    one
    exit
fi
log "a backup every day at $HOUR:00 UTC into $OUT_DIR (keeping $KEEP)"
while true; do
    now=$(date -u +%s)
    next=$(date -u -d "@$now" +%Y-%m-%d 2>/dev/null || date -u -r "$now" +%Y-%m-%d)
    hh=$(printf %02d "$HOUR")
    at=$(date -u -d "$next $hh:00:00" +%s 2>/dev/null || date -u -j -f "%Y-%m-%d %H:%M:%S" "$next $hh:00:00" +%s)
    [ "$at" -le "$now" ] && at=$((at + 86400))
    sleep $((at - now))
    one || log "this backup failed; trying again tomorrow"
done
