#!/usr/bin/env bash
# Restore drill: decrypt a backup.sh directory into THROWAWAY Postgres/MySQL/Mongo containers
# and compare every table/collection count with the counts recorded at backup time.
# It never uses docker compose and never touches the live project: everything it creates is
# named <RESTORE_PROJECT>-*, labelled, and removed on exit (KEEP=1 keeps it for inspection).
#
#   restore.sh <backup dir> <age identity file>
#
#   RESTORE_PROJECT  name prefix for the throwaway containers/volumes/network (default lprestore)
#   RESTORE_ONLY     subset of "postgres mysql mongo" to restore (default: all three)
#   KEEP=1           leave the throwaway containers running; remove them later with
#                    docker rm -f <P>-postgres <P>-mysql <P>-mongo; docker volume rm <P>-pg <P>-mysql <P>-mongo; docker network rm <P>-net
#
# Exit 0: every count matches. Exit 1: a restore error or a count mismatch (diff printed).
# The identity file is the age PRIVATE key from the owner's password manager; it is read in
# place and never copied. Prefer running this off the host (scp the backup dir to a laptop).
set -euo pipefail

BACKUP="${1:?usage: restore.sh <backup dir> <age identity file>}"
IDENTITY="${2:?usage: restore.sh <backup dir> <age identity file>}"
here="$(dirname "$(readlink -f "$0")")"
# shellcheck source=counts.sh
. "$here/counts.sh"
P="${RESTORE_PROJECT:-lprestore}"
ONLY="${RESTORE_ONLY:-postgres mysql mongo}"
LABEL="com.launchpad.restore-drill=$P"

die() { echo "restore: $*" >&2; exit 2; }
command -v age >/dev/null || die "install age"
command -v docker >/dev/null || die "install docker"
[ -d "$BACKUP" ] || die "no such backup dir: $BACKUP"
[ -r "$IDENTITY" ] || die "cannot read identity file: $IDENTITY"
IDENTITY="$(readlink -f "$IDENTITY")"

[[ "$P" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "RESTORE_PROJECT must be lowercase letters, digits, - or _"
live_name="$(sed -n 's/^name:[[:space:]]*//p' "$here/docker-compose.prod.yml" 2>/dev/null | head -1)"
for forbidden in launchpad "${live_name:-launchpad}" "${COMPOSE_PROJECT_NAME:-}"; do
    [ -n "$forbidden" ] && [ "$P" = "$forbidden" ] && die "RESTORE_PROJECT '$P' is a live project name; pick another"
done
existing="$(docker ps -aq --filter "name=^/$P-" ; docker volume ls -q --filter "name=^$P-"; docker network ls -q --filter "name=^$P-net\$")"
[ -z "$existing" ] || die "containers/volumes/network named $P-* already exist; remove them or set RESTORE_PROJECT"

cd "$BACKUP"
echo "== verify checksums"
sha256sum --quiet -c SHA256SUMS || die "checksum mismatch in $BACKUP"

work="$(mktemp -d)"
created=()
cleanup() {
    local rc=$?
    if [ "${KEEP:-0}" = 1 ] && [ "${#created[@]}" -gt 0 ]; then
        echo "KEEP=1: left ${created[*]} running"
    else
        for c in "${created[@]}"; do
            case "$c" in
                container:*) docker rm -f -v "${c#container:}" >/dev/null 2>&1 || true ;;
            esac
        done
        for c in "${created[@]}"; do
            case "$c" in
                volume:*) docker volume rm "${c#volume:}" >/dev/null 2>&1 || true ;;
                network:*) docker network rm "${c#network:}" >/dev/null 2>&1 || true ;;
            esac
        done
        [ "${#created[@]}" -eq 0 ] || echo "removed the throwaway $P-* containers, volumes and network"
    fi
    rm -rf "$work"
    exit "$rc"
}
trap cleanup EXIT INT TERM

echo "== decrypt the recorded counts (checks the key before anything starts)"
if [ -f COUNTS.tsv.age ]; then
    age -d -i "$IDENTITY" COUNTS.tsv.age > "$work/expected.tsv" || die "cannot decrypt with $IDENTITY"
else
    echo "WARN  no COUNTS.tsv.age (backup older than the counts manifest): restore only, no comparison"
    : > "$work/expected.tsv"
fi

image_of() { # the image the live stack uses for a service, so the drill matches production
    awk -v svc="  $1:" '$0 == svc {f = 1; next} f && /^[[:space:]]+image:/ {print $2; exit}' "$here/docker-compose.prod.yml"
}
secret() { head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'; }
wants() { [[ " $ONLY " == *" $1 "* ]]; }

need=0
for e in $ONLY; do
    case "$e" in postgres|mysql|mongo) ;; *) die "RESTORE_ONLY: unknown engine '$e'" ;; esac
    [ -f "$e.gz.age" ] || die "missing $e.gz.age in $BACKUP"
    need=$(( need + $(stat -c %s "$e.gz.age") ))
done
root_dir="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)"
free_kb="$(df -Pk "$root_dir" 2>/dev/null | awk 'NR==2 {print $4}')"
if [ -n "$free_kb" ] && [ $(( need * 20 / 1024 )) -gt "$free_kb" ]; then
    echo "WARN  free space under $root_dir ($(( free_kb / 1024 )) MB) may be too small for the restored data (compressed dumps: $(( need / 1048576 )) MB)"
fi

echo "== start throwaway datastores ($P-*)"
docker network create --internal --label "$LABEL" "$P-net" >/dev/null
created+=("network:$P-net")
start() { # engine, volume mount point, memory, image args...
    local e="$1" mount="$2" mem="$3"; shift 3
    docker volume create --label "$LABEL" "$P-$e" >/dev/null
    created+=("volume:$P-$e")
    docker run -d --name "$P-$e" --label "$LABEL" --network "$P-net" --memory "$mem" \
        -v "$P-$e:$mount" "$@" >/dev/null
    created+=("container:$P-$e")
}
wants postgres && start postgres /var/lib/postgresql/data 1g \
    -e POSTGRES_USER=postgres -e "POSTGRES_PASSWORD=$(secret)" "$(image_of postgres)"
wants mysql && start mysql /var/lib/mysql 768m \
    -e "MYSQL_ROOT_PASSWORD=$(secret)" "$(image_of mysql)" --innodb-buffer-pool-size=128M
# No MONGO_INITDB_ROOT_*: no auth and no init restart, and the dump's own users are skipped.
wants mongo && start mongo /data/db 768m "$(image_of mongo)" --wiredTigerCacheSizeGB 0.25

# TCP probes on purpose: each image's init runs a temporary socket-only server first.
ready() {
    case "$1" in
        postgres) docker exec "$P-postgres" pg_isready -q -h 127.0.0.1 -U postgres ;;
        mysql) docker exec "$P-mysql" sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqladmin ping -h 127.0.0.1 -uroot --silent' ;;
        mongo) [ "$(docker exec "$P-mongo" mongosh --quiet --eval 'db.adminCommand({ping: 1}).ok' 2>/dev/null)" = 1 ] ;;
    esac
}
for e in $ONLY; do
    for _ in $(seq 1 90); do ready "$e" >/dev/null 2>&1 && break; sleep 2; done
    ready "$e" >/dev/null 2>&1 || die "$P-$e did not become ready; see: docker logs $P-$e"
done

decrypt() { age -d -i "$IDENTITY" "$1.gz.age" | gunzip; }
failed=0
echo "== restore"
if wants postgres; then
    decrypt postgres | docker exec -i "$P-postgres" psql -U postgres -d postgres -q -v ON_ERROR_STOP=0 \
        > /dev/null 2> "$work/postgres.err" || true
    # pg_dumpall re-creates the bootstrap superuser; "already exists" for it is expected noise.
    unexpected="$(grep -E '^(psql:.*)?ERROR' "$work/postgres.err" | grep -vc 'already exists' || true)"
    if [ "$unexpected" != 0 ]; then
        echo "FAIL  postgres: $unexpected unexpected errors, first ones:"; grep -E 'ERROR' "$work/postgres.err" | grep -v 'already exists' | head -5
        failed=1
    else
        echo "ok    postgres restored"
    fi
fi
if wants mysql; then
    # The dump replaces mysql.user; without FLUSH PRIVILEGES the running server keeps the
    # throwaway root password, so the counts below must run before any restart.
    # shellcheck disable=SC2016
    if decrypt mysql | docker exec -i "$P-mysql" sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot' 2> "$work/mysql.err"; then
        echo "ok    mysql restored"
    else
        echo "FAIL  mysql restore:"; grep -v 'Using a password' "$work/mysql.err" | head -5; failed=1
    fi
fi
if wants mongo; then
    if decrypt mongo | docker exec -i "$P-mongo" mongorestore --archive --drop --quiet \
        --nsExclude 'admin.*' --nsExclude 'config.*' --nsExclude 'local.*' 2> "$work/mongo.err"; then
        echo "ok    mongo restored"
    else
        echo "FAIL  mongo restore:"; head -5 "$work/mongo.err"; failed=1
    fi
fi

echo "== compare counts"
: > "$work/actual.tsv"
wants postgres && counts_postgres docker exec -i "$P-postgres" >> "$work/actual.tsv"
wants mysql && counts_mysql docker exec -i "$P-mysql" >> "$work/actual.tsv"
wants mongo && counts_mongo docker exec -i "$P-mongo" >> "$work/actual.tsv"
LC_ALL=C sort -o "$work/actual.tsv" "$work/actual.tsv"
pattern="$(echo "$ONLY" | tr ' ' '|')"
grep -E "^($pattern):" "$work/expected.tsv" | LC_ALL=C sort > "$work/expected.only.tsv" || true

tables="$(wc -l < "$work/actual.tsv")"
rows="$(awk -F'\t' '{s += $2} END {print s + 0}' "$work/actual.tsv")"
if [ ! -s "$work/expected.only.tsv" ]; then
    echo "restored $tables tables/collections, $rows rows; nothing recorded to compare against"
elif diff -u --label "recorded at backup" --label "restored" "$work/expected.only.tsv" "$work/actual.tsv" > "$work/diff"; then
    echo "ok    $tables tables/collections, $rows rows: every count matches the backup"
else
    echo "FAIL  counts differ (- recorded at backup, + restored):"
    grep -E '^[-+][a-z]' "$work/diff" | head -50
    failed=1
fi

[ "$failed" = 0 ] && echo "restore drill OK: $BACKUP" || { echo "restore drill FAILED: $BACKUP" >&2; exit 1; }
