#!/usr/bin/env bash
# Logical dumps of every datastore, age-encrypted, kept 7 days locally and optionally
# copied to S3 with a WRITE-ONLY credential (bucket with Object Lock). The private key
# for BACKUP_AGE_RECIPIENT lives only in the owner's password manager, never on this box.
#
#   cron (root, 03:00 UTC):  /opt/launchpad/backup.sh
#   before every release:    backup.sh --predeploy   (called by deploy.sh)
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
C="docker compose -f docker-compose.prod.yml"

[ -f ./backup.conf ] && . ./backup.conf
: "${BACKUP_AGE_RECIPIENT:?set BACKUP_AGE_RECIPIENT (age public key) in /opt/launchpad/backup.conf}"
command -v age >/dev/null || { echo "install age" >&2; exit 2; }

label="${1:-nightly}"; label="${label#--}"
root="${BACKUP_DIR:-/var/backups/launchpad}"
out="$root/$(date -u +%Y-%m-%dT%H%M%SZ)-$label"
install -d -m 700 "$out"

dump() { # name, then the command to run inside the container
    local name="$1"; shift
    "$@" | gzip -9 | age -r "$BACKUP_AGE_RECIPIENT" > "$out/$name.gz.age"
    [ -s "$out/$name.gz.age" ] || { echo "empty dump: $name" >&2; exit 1; }
}

dump postgres $C exec -T postgres sh -c 'pg_dumpall -U "$POSTGRES_USER"'
dump mysql    $C exec -T mysql    sh -c 'mysqldump --all-databases --single-transaction -uroot -p"$MYSQL_ROOT_PASSWORD"'
dump mongo    $C exec -T mongo    sh -c 'mongodump --archive --quiet -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin'

( cd "$out" && sha256sum ./*.age > SHA256SUMS )

if [ -n "${BACKUP_S3_URI:-}" ]; then
    aws s3 cp --recursive --only-show-errors "$out" "$BACKUP_S3_URI/$(basename "$out")/"
fi

# Retention: 7 newest nightly dirs (pre-deploy dumps age out with them).
ls -1dt "$root"/*/ 2>/dev/null | tail -n +15 | xargs -r rm -rf --
echo "backup ok: $out"
