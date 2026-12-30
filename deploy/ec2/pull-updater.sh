#!/usr/bin/env bash
# Pull-based release updater. Opt-in: nothing installs or runs this until the owner follows
# RUNBOOK §6d. One tick: fetch the signed release pointer, verify it, check the images exist, and
# run promote.sh <sha> --mode production (which snapshots, deploys, and rolls back on failure).
#
#   pull-updater.sh [--dry-run]
#
# Trust: a release is authorised only by a pointer signed with an SSH key whose public half is
# pinned in updater/allowed_signers (root-owned, on the host). The URL is not trusted: whoever
# controls it (or CI, or GitHub) cannot make the host deploy anything without the offline key.
# The pointer carries a sequence number (strictly increasing, so an old pointer cannot be replayed)
# and an expiry (so a stale pointer cannot be applied later).
#
# Config, /opt/launchpad/updater.conf (KEY=value lines, sourced as shell):
#   POINTER_URL=https://.../release-pointer    required; the signature is fetched from POINTER_URL.sig
#   SIGNERS_FILE=updater/allowed_signers       default; relative paths are under /opt/launchpad
#   SIGNER_IDENTITY=launchpad-release          principal in allowed_signers
#
# Exit: 0 ok or nothing to do, 75 another deploy holds the lock (retry next tick), 1 refused/failed.
set -euo pipefail

dry=0
case "${1:-}" in "") ;; --dry-run) dry=1 ;; *) echo "usage: pull-updater.sh [--dry-run]" >&2; exit 2 ;; esac

cd "$(dirname "$(readlink -f "$0")")"
log() { echo "$(date -u +%FT%TZ) updater: $*"; }
refuse() { log "REFUSED: $*" >&2; exit 1; }

conf="${UPDATER_CONF:-./updater.conf}"
[ -f "$conf" ] || refuse "no $conf (the updater is opt-in; see RUNBOOK §6d)"
POINTER_URL="" SIGNERS_FILE=updater/allowed_signers SIGNER_IDENTITY=launchpad-release
# shellcheck source=/dev/null
. "$conf"
[[ "$POINTER_URL" =~ ^https://[^[:space:]]+$ ]] || refuse "POINTER_URL must be an https URL"
[ -s "$SIGNERS_FILE" ] || refuse "no pinned signer file at $SIGNERS_FILE"
if [ "${LAUNCHPAD_TEST_HOST:-0}" != 1 ]; then
    [ "$(stat -c %u "$SIGNERS_FILE")" = 0 ] && [ -z "$(find "$SIGNERS_FILE" -perm /022)" ] \
        || refuse "$SIGNERS_FILE must be owned by root and not group/world writable"
fi

mkdir -p releases
exec 8>releases/updater.lock
flock -n 8 || { log "another updater run is in progress"; exit 75; }

state=releases/updater.state
state_value() { { sed -n "s/^$1=//p" "$state" 2>/dev/null || true; } | tail -1; }
applied_seq="$(state_value applied_seq)"; applied_seq="${applied_seq:-0}"
failed_seq="$(state_value failed_seq)"; failed_seq="${failed_seq:-0}"
write_state() { printf 'applied_seq=%s\nfailed_seq=%s\n' "$1" "$2" > "$state"; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fetch() { curl -fsS --proto '=https' --max-time 30 --max-filesize 4096 -o "$2" "$1" || refuse "could not fetch $1"; }
fetch "$POINTER_URL" "$work/pointer"
fetch "$POINTER_URL.sig" "$work/pointer.sig"

ssh-keygen -Y verify -f "$SIGNERS_FILE" -I "$SIGNER_IDENTITY" -n launchpad-release -s "$work/pointer.sig" < "$work/pointer" >/dev/null 2>&1 \
    || refuse "pointer signature does not verify against $SIGNERS_FILE"

# Parse only after the signature holds, and strictly, so a signed typo cannot reach a command line.
[ "$(sed -n 1p "$work/pointer")" = "launchpad-release v1" ] || refuse "unknown pointer format"
unexpected="$(sed 1d "$work/pointer" | grep -vxE 'sha=[0-9a-f]{7}|seq=[0-9]{1,9}|mode=production|issued=[0-9TZ:-]+|expires=[0-9TZ:-]+' || true)"
[ -z "$unexpected" ] || refuse "pointer has unexpected lines"
field() { sed -n "s/^$1=//p" "$work/pointer"; }
sha="$(field sha)"; seq="$(field seq)"; expires="$(field expires)"
[ -n "$sha" ] && [ -n "$seq" ] && [ -n "$expires" ] && [ "$(field mode)" = production ] \
    || refuse "pointer is missing sha, seq, expires or mode=production"
exp_epoch="$(date -u -d "$expires" +%s 2>/dev/null)" || refuse "unreadable expires"
[ "$exp_epoch" -gt "$(date -u +%s)" ] || refuse "pointer expired at $expires"
log "pointer ok: sha $sha seq $seq (applied seq $applied_seq, failed seq $failed_seq)"

[ "$seq" -gt "$applied_seq" ] || { log "seq $seq is not newer than applied $applied_seq: nothing to do"; exit 0; }
[ "$seq" -gt "$failed_seq" ] || { log "seq $seq already failed here; publish a new seq to retry"; exit 0; }

current="$(sed -n 's/^TAG=//p' .env | tail -1)"
user="$(sed -n 's/^DOCKER_USERNAME=//p' .env | tail -1)"
[ -n "$user" ] || refuse "no DOCKER_USERNAME in .env"
if [ "$current" = "$sha" ]; then
    log "already running $sha"
    [ "$dry" = 1 ] || write_state "$seq" "$failed_seq"
    exit 0
fi

services=(gateway-service auth-service user-service notification-service payment-service
          application-service application-worker infrastructure-service infrastructure-worker frontend)
for svc in "${services[@]}"; do
    docker manifest inspect "$user/launchpad-$svc:$sha" >/dev/null 2>&1 \
        || refuse "image $user/launchpad-$svc:$sha does not exist (yet)"
done
log "all ${#services[@]} images exist for $sha"

if [ "$dry" = 1 ]; then
    log "dry run: would run promote.sh $sha --mode production ($current -> $sha)"
    exit 0
fi

log "promoting $current -> $sha"
rc=0
./promote.sh "$sha" --mode production || rc=$?
case "$rc" in
    0) write_state "$seq" "$failed_seq"; log "promoted $sha" ;;
    75) log "another deploy is running; will retry next tick"; exit 75 ;;
    *) write_state "$applied_seq" "$seq"; refuse "promote.sh $sha exited $rc (it rolls back on failure; see its output above)" ;;
esac
